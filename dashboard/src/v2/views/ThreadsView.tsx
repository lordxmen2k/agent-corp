import React, { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, Bot, Thread, ThinkingMode } from "../lib/api";
import { BotPortrait } from "../BotPortrait";

function timeAgo(t: number): string {
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

function humanState(thread: Thread, live: any | null): { label: string; tone: string; sub: string } {
  // Priority: live.state > thread.state
  const st = (live && live.state) || thread.state;
  // v2.1: pull the kernel-side failure note (persisted by
  // poll_thread when the legacy task is failed/abandoned). Shown
  // so the user sees WHY it failed instead of guessing.
  const failureReason =
    live?.failure_reason ||
    (live && (live.state === "failed" || live.state === "abandoned")
      ? live.last_message?.body?.note
      : null) ||
    (thread as any).failure_reason ||
    null;
  if (st === "delivered" || st === "done") return { label: "Done", tone: "text-accent", sub: "Final result ready." };
  if (st === "failed") return {
    label: "Failed",
    tone: "text-danger",
    sub: failureReason || live?.last_message?.body?.note || "Something went wrong.",
  };
  if (st === "declined") return { label: "Declined", tone: "text-amber", sub: live?.last_message?.body?.note || "The Bot passed on this one." };
  if (st === "awaiting_user" || st === "blocked") return { label: "Waiting on you", tone: "text-amber", sub: "The Bot has a question." };
  if (st === "abandoned") return {
    label: "Abandoned",
    tone: "text-text-muted",
    sub: failureReason || "The runtime stopped retrying. Try re-submitting the brief.",
  };
  // live (running) — describe the last action in plain English
  const last = live?.last_message?.body;
  if (last?.action === "thinking") return { label: "Working on it", tone: "text-cyan", sub: "Thinking through the brief…" };
  if (last?.action === "calling_tool") return { label: "Working on it", tone: "text-cyan", sub: `Using ${last.note || "a tool"}…` };
  if (last?.action === "talking") return { label: "Working on it", tone: "text-cyan", sub: "Drafting the final answer…" };
  if (last?.action === "received event") return { label: "Picking this up", tone: "text-cyan", sub: "Just got the request." };
  return { label: "Working on it", tone: "text-cyan", sub: "In progress." };
}

function listHumanLabel(thread: Thread, live: any | null): { label: string; tone: string } {
  const h = humanState(thread, live);
  return { label: h.label, tone: h.tone };
}

export function ThreadsView() {
  const [threads, setThreads] = useState<Thread[]>([]);
  const [bots, setBots] = useState<Bot[]>([]);
  const [liveMap, setLiveMap] = useState<Record<string, any>>({});
  const [selected, setSelected] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [showNew, setShowNew] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [filter, setFilter] = useState<"all" | "active" | "done" | "waiting">("all");
  const [searchParams, setSearchParams] = useSearchParams();

  // v2.1.4: keep the URL `?thread=` in sync when the user clicks a
  // row, so the polling refresh's auto-select-from-URL logic doesn't
  // override the click. Without this, clicking Y while URL still says
  // ?thread=X caused every 4s poll to reset selected back to X.
  const selectThread = (id: string | null) => {
    setSelected(id);
    const sp = new URLSearchParams(searchParams);
    if (id) sp.set("thread", id);
    else sp.delete("thread");
    setSearchParams(sp, { replace: true });
  };

  // v2.1.4 bug fix: the polling `refresh` was defined inside the
  // component body, so its closure captured `selected = null` from
  // the initial render and never updated. Every 4s poll then ran
  // `if (!selected && ...) selectThread(t.threads[0].id)`, which
  // ALWAYS fired and overwrote whatever the user just clicked.
  //
  // Fix: read the latest `selected` from a ref so the polling logic
  // sees the current selection and skips the auto-pick on subsequent
  // polls (matching what the user actually wants).
  const selectedRef = React.useRef<string | null>(null);
  React.useEffect(() => {
    selectedRef.current = selected;
  }, [selected]);

  const refresh = async () => {
    try {
      const [t, b] = await Promise.all([api.listThreads(), api.listBots()]);
      setThreads(t.threads);
      setBots(b.bots);
      // v2.1.4: hydrate live state for the most recent 12 AND for
      // the currently selected thread (if any). The selected thread
      // is what drives the right detail panel, so its live data
      // (deliverables, failure_reason, working state) must be fresh
      // every poll regardless of where it ranks in the list.
      //
      // v2.1.4: use selectedRef.current so the polling closure sees
      // the current selected, not the stale one captured when refresh
      // was first defined on mount.
      const top = [...t.threads].sort((a, b) => b.updated_at - a.updated_at).slice(0, 12);
      const ids = new Set(top.map((th) => th.id));
      if (selectedRef.current && t.threads.some((th) => th.id === selectedRef.current)) ids.add(selectedRef.current);
      const liveEntries = await Promise.all(
        Array.from(ids).map(async (id) => {
          try {
            return [id, await api.threadLive(id)] as const;
          } catch {
            return [id, null] as const;
          }
        }),
      );
      const map: Record<string, any> = {};
      for (const [id, live] of liveEntries) if (live) map[id] = live;
      setLiveMap(map);
      // Auto-select from query string ONLY on first load. After the
      // user has selected a thread (with selectThread writing the URL),
      // subsequent polls MUST NOT clobber the user's choice. Without
      // this guard, every 4s poll would re-read the URL and reset
      // selected to ?thread=… even if the user just clicked a
      // different row.
      const fromQuery = searchParams.get("thread");
      if (!selectedRef.current && fromQuery && t.threads.some((th) => th.id === fromQuery)) {
        setSelected(fromQuery);
      } else if (!selectedRef.current && t.threads.length) {
        // First mount: pick the first thread so the right panel has
        // something to show. After this, the ref stays set and no
        // future poll will ever auto-pick.
        selectThread(t.threads[0].id);
      }
    } catch (e: any) {
      setErr(String(e));
    }
  };

  useEffect(() => {
    refresh();
    const it = setInterval(refresh, 4000);
    return () => clearInterval(it);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Re-select from query when it changes
  useEffect(() => {
    const fromQuery = searchParams.get("thread");
    if (fromQuery) {
      // v2.1.3: depend on `threads` too — if the URL has ?thread=X
      // but the threads list hasn't loaded yet (initial mount race),
      // setting `selected` from the query is silently skipped. Re-run
      // when threads arrives so deep links actually open the panel.
      //
      // v2.1.4 patch: only call setSelected if it actually changes
      // the value. Otherwise React batches the no-op setSelected with
      // the click's setSelected and one of the two gets clobbered
      // depending on which renders last.
      if (threads.some((th) => th.id === fromQuery) && selected !== fromQuery) {
        setSelected(fromQuery);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams, threads]);

  const sortedThreads = useMemo(() => {
    let list = [...threads];
    if (filter === "active") list = list.filter((t) => t.state === "open" || t.state === "awaiting_bot");
    else if (filter === "waiting") list = list.filter((t) => t.state === "awaiting_user");
    else if (filter === "done") list = list.filter((t) => t.state === "done");
    return list.sort((a, b) => b.updated_at - a.updated_at);
  }, [threads, filter]);

  const sel = threads.find((t) => t.id === selected) || null;
  // v2.1.4: the list endpoint returns a slim thread (no brief); the
  // detail view needs the full record. Fetch the full thread once
  // when selected changes and merge into local state so the brief
  // and failure_reason panels render.
  //
  // v2.1.4 patch: reset selectedFull to null at the start of the
  // effect so we never briefly render the PREVIOUS thread's full
  // data while the new fetch is in flight (the `??` operator would
  // otherwise keep the old record visible until the new fetch lands,
  // which makes the right panel look stale for 100-300ms after every
  // click). Falling through to `sel` (slim thread) for a moment is
  // a much smaller visual hit than flashing the wrong thread.
  const [selectedFull, setSelectedFull] = React.useState<Thread | null>(null);
  React.useEffect(() => {
    if (!selected) {
      setSelectedFull(null);
      return;
    }
    setSelectedFull(null);
    let cancelled = false;
    (async () => {
      try {
        const full = await api.getThread(selected);
        if (!cancelled) setSelectedFull(full);
      } catch {
        if (!cancelled) setSelectedFull(null);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [selected]);
  const renderedThread = selectedFull ?? sel;

  return (
    <div className="h-full flex">
      {/* Left: thread list */}
      <div className="w-96 border-r border-[var(--border)] flex flex-col">
        <div className="px-5 py-4 border-b border-[var(--border)] flex items-center gap-2">
          <h2 className="text-sm font-medium flex-1">Threads</h2>
          <Link to="/v2/home" className="text-xs px-3 py-1.5 rounded-md bg-accent text-bg hover:bg-accent/90 transition-colors">
            + New
          </Link>
        </div>
        <div className="px-5 py-2 border-b border-[var(--border)] flex gap-1.5 text-xs">
          {(["all", "active", "waiting", "done"] as const).map((f) => (
            <button
              key={f}
              onClick={() => setFilter(f)}
              className={[
                "px-2 py-1 rounded-md transition-colors",
                filter === f ? "bg-accent-soft text-accent" : "text-text-muted hover:text-text",
              ].join(" ")}
            >
              {f}
            </button>
          ))}
        </div>
        <div className="flex-1 overflow-y-auto">
          {sortedThreads.length === 0 && (
            <div className="p-6 text-text-muted text-sm text-center">
              No threads here yet.
              <div className="mt-2">
                <Link to="/v2/home" className="text-accent text-xs hover:underline">
                  Submit a brief on Home →
                </Link>
              </div>
            </div>
          )}
          {sortedThreads.map((t) => {
            const lh = listHumanLabel(t, liveMap[t.id]);
            const bot = bots.find((b) => t.assigned_bots.includes(b.id));
            return (
              <button
                key={t.id}
                onClick={() => selectThread(t.id)}
                className={[
                  "w-full text-left px-5 py-3 border-b border-[var(--border)] transition-colors",
                  selected === t.id ? "bg-accent-soft" : "hover:bg-card",
                ].join(" ")}
              >
                <div className="flex items-center gap-2">
                  {bot && <BotPortrait role={bot.name} size={20} />}
                  <span className="font-medium text-sm truncate flex-1">{t.title}</span>
                  <span className={`text-[10px] uppercase tracking-widest ${lh.tone}`}>{lh.label}</span>
                </div>
                <div className="flex items-center justify-between mt-1 text-[11px] text-text-dim">
                  <span className="truncate">{bot?.name || "Unassigned"}</span>
                  <span>{timeAgo(t.updated_at)}</span>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Right: detail */}
      <div className="flex-1 overflow-y-auto">
        {err && <div className="m-5 text-danger text-sm">{err}</div>}
        {showNew && (
          <NewThreadDialog
            bots={bots}
            onClose={() => setShowNew(false)}
            onCreated={(id) => {
              setShowNew(false);
              selectThread(id);
              refresh();
            }}
          />
        )}
        {renderedThread && !showNew && (
          <ThreadDetail
            key={renderedThread.id}
            thread={renderedThread}
            bots={bots}
            live={liveMap[renderedThread.id]}
            showAdvanced={showAdvanced}
            setShowAdvanced={setShowAdvanced}
            refresh={refresh}
          />
        )}
      </div>
    </div>
  );
}


function NewThreadDialog({ bots, onClose, onCreated }: { bots: Bot[]; onClose: () => void; onCreated: (id: string) => void }) {
  const [title, setTitle] = useState("");
  const [brief, setBrief] = useState("");
  const [assigned, setAssigned] = useState<string[]>(bots.length ? [bots[0].id] : []);
  const [thinking, setThinking] = useState<ThinkingMode | "inherit_from_bot">("inherit_from_bot");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const create = async () => {
    if (!title.trim() && !brief.trim()) {
      setErr("Give it a title or a brief");
      return;
    }
    setBusy(true);
    try {
      const r = await api.openThread({
        title: (title.trim() || brief.trim().slice(0, 60)),
        brief: brief.trim() || title.trim(),
        assigned_bots: assigned,
        thinking_mode_override: thinking,
      });
      onCreated(r.id);
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="p-6 max-w-xl">
      <h2 className="text-lg font-semibold mb-1">New thread</h2>
      <p className="text-sm text-text-muted mb-4">Or just use the Home page — this dialog is here for power users who want to skip the friendly submit box.</p>
      {err && <div className="text-danger text-sm mb-3">{err}</div>}
      <label className="block text-xs uppercase tracking-widest text-text-muted mb-1">Title</label>
      <input
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        placeholder="Short label"
        className="w-full rounded-md px-3 py-2 text-sm focus:outline-none mb-3"
        autoFocus
      />
      <label className="block text-xs uppercase tracking-widest text-text-muted mb-1">Brief</label>
      <textarea
        value={brief}
        onChange={(e) => setBrief(e.target.value)}
        rows={4}
        placeholder="What do you want done?"
        className="w-full rounded-md px-3 py-2 text-sm focus:outline-none mb-3"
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
            <span className="text-text-dim text-xs">{b.tagline}</span>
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
            {m === "inherit_from_bot" ? "Use bot default" : m === "auto" ? "Balanced" : m === "always" ? "Thorough" : "Quick"}
          </button>
        ))}
      </div>
      <div className="flex gap-3">
        <button
          onClick={create}
          disabled={busy}
          className="px-4 py-2 rounded-md bg-accent text-bg font-medium text-sm hover:bg-accent/90 disabled:opacity-50"
        >
          {busy ? "Creating…" : "Create"}
        </button>
        <button onClick={onClose} className="px-4 py-2 rounded-md border border-[var(--border)] text-text-muted text-sm">
          Cancel
        </button>
      </div>
    </div>
  );
}


function ThreadDetail({ thread, bots, live, showAdvanced, setShowAdvanced, refresh }: {
  thread: Thread;
  bots: Bot[];
  live: any | null;
  showAdvanced: boolean;
  setShowAdvanced: (b: boolean) => void;
  refresh: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const bot_ = bots.find((b) => thread.assigned_bots.includes(b.id));
  const hs = humanState(thread, live);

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
    <div className="p-6 max-w-3xl min-w-0 w-full">
      <div className="flex items-center gap-2 mb-1">
        <span className={`w-2 h-2 rounded-full ${hs.tone.replace("text-", "bg-")} ${thread.state === "open" ? "animate-pulse" : ""}`} />
        <span className={`text-xs uppercase tracking-widest ${hs.tone}`}>{hs.label}</span>
        <span className="text-xs text-text-dim">·</span>
        <span className="text-xs text-text-muted">{timeAgo(thread.updated_at)}</span>
      </div>
      <h2 className="text-2xl font-semibold tracking-tight">{thread.title}</h2>
      <p className="text-sm text-text-muted mt-1.5">{hs.sub}</p>

      {/* Bot doing the work */}
      {bot_ && (
        <div className="mt-5 rounded-lg border border-[var(--border)] bg-card p-3 flex items-center gap-3">
          <BotPortrait role={bot_.name} size={40} />
          <div className="flex-1">
            <div className="font-medium">{bot_.name}</div>
            <div className="text-xs text-text-muted">{bot_.tagline}</div>
          </div>
          <Link to={`/v2/team`} className="text-xs text-text-dim hover:text-text-muted">
            View on Team →
          </Link>
        </div>
      )}

      {/* Brief */}
      {thread.brief && (
        <div className="mt-5">
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">Brief</div>
          <div className="rounded-lg border border-[var(--border)] bg-bg-elev p-3 text-sm whitespace-pre-wrap">
            {thread.brief}
          </div>
        </div>
      )}

      {/* v2.1.3: Deliverables. When the worker has written a file
          even though the legacy orchestrator hasn't formally
          transitioned the task to DELIVERED (e.g. Sales yellow
          verdict, or CEO slow to call update_task), the file still
          goes here so the user can see it. Shown when state is
          "open" too — sometimes the work is done while the legacy
          task is still being audited. */}
      {live?.deliverables && live.deliverables.length > 0 && (
        <div className="mt-5">
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">
            Deliverable{live.deliverables.length > 1 ? "s" : ""}
            {hs.label !== "Done" && (
              <span className="ml-2 normal-case tracking-normal text-text-dim">
                — runtime state still catching up
              </span>
            )}
          </div>
          <div className="space-y-2">
            {live.deliverables.map((f: any) => (
              <div key={f.path} className="rounded-lg border border-[var(--border)] bg-bg-elev overflow-hidden">
                <div className="px-3 py-2 border-b border-[var(--border)] bg-bg flex items-center gap-2">
                  <span className="text-xs text-text-muted flex-1 truncate font-mono">{f.name}</span>
                  <span className="text-[10px] text-text-dim font-mono">
                    {Math.ceil(f.bytes / 1024)} KB
                  </span>
                  {/* v2.1.6: download button. The backend exposes the file
                      as /api/companies/{id}/deliverables/raw?path=... which
                      streams the bytes with Content-Disposition: attachment.
                      Clicking it triggers a browser download with the
                      original filename (basename of f.path). For images we
                      also offer an "open in new tab" link so the user can
                      preview the rendered PNG/SVG without downloading first. */}
                  {f.content_type && f.content_type.startsWith("image/") && (
                    <a
                      href={api.deliverableUrl(companyId, f.path)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-[10px] text-accent hover:underline font-mono"
                      title="Open image in a new tab"
                    >
                      Preview
                    </a>
                  )}
                  <a
                    href={api.deliverableUrl(companyId, f.path)}
                    download={f.name}
                    className="px-2 py-1 rounded text-[10px] font-mono bg-accent/20 text-accent hover:bg-accent/30 border border-accent/40"
                    title={`Download ${f.name}`}
                  >
                    Download
                  </a>
                </div>
                {/* For images, render an <img> preview alongside the text
                    content so they can see the rendered file before
                    downloading. The text fallback stays for non-images. */}
                {f.content_type && f.content_type.startsWith("image/") ? (
                  <div className="p-3 flex flex-col items-center gap-2">
                    <img
                      src={api.deliverableUrl(companyId, f.path)}
                      alt={f.name}
                      className="max-h-96 max-w-full rounded border border-[var(--border)]"
                    />
                  </div>
                ) : (
                  <pre className="p-3 text-sm whitespace-pre-wrap font-mono leading-relaxed max-h-96 overflow-y-auto overflow-x-auto break-words min-w-0">
                    {String(f.content || "").slice(0, 16000)}
                  </pre>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {err && <div className="mt-4 text-danger text-sm">{err}</div>}

      {/* Actions */}
      <div className="mt-6 flex flex-wrap items-center gap-2">
        {!live?.legacy_job_id && (
          <button
            disabled={busy || thread.state === "done"}
            onClick={dispatch}
            className="px-4 py-2 rounded-md bg-accent text-bg font-medium text-sm hover:bg-accent/90 disabled:opacity-50"
          >
            {busy ? "Dispatching…" : thread.state === "open" ? "Dispatch → runtime" : "Re-dispatch"}
          </button>
        )}
        <button
          onClick={() => setShowAdvanced(!showAdvanced)}
          className={[
            "px-3 py-2 rounded-md border text-xs transition-colors",
            showAdvanced
              ? "border-accent/50 bg-accent-soft text-accent"
              : "border-[var(--border)] text-text-muted hover:text-text",
          ].join(" ")}
        >
          {showAdvanced ? "Hide advanced" : "Advanced"}
        </button>
      </div>

      {/* Advanced: live JSON + state machine */}
      {showAdvanced && (
        <div className="mt-5 space-y-3">
          <div className="rounded-lg border border-amber/30 bg-amber/5 p-3">
            <div className="text-[10px] uppercase tracking-widest text-amber mb-2">Advanced · raw state</div>
            <div className="grid grid-cols-2 gap-2 text-xs mb-3">
              <KV k="state" v={thread.state} />
              <KV k="kind" v={thread.kind} />
              <KV k="thinking" v={thread.thinking_mode_override} />
              <KV k="created" v={new Date(thread.created_at * 1000).toLocaleString()} />
              <KV k="updated" v={new Date(thread.updated_at * 1000).toLocaleString()} />
              <KV k="id" v={thread.id} />
              {live?.legacy_job_id && <KV k="legacy job" v={live.legacy_job_id} />}
            </div>
          </div>

          {live && (
            <details className="rounded-lg border border-[var(--border)] bg-card p-3">
              <summary className="text-xs text-text-muted cursor-pointer">Full live payload (JSON)</summary>
              <pre className="mt-2 text-[11px] font-mono text-text-muted whitespace-pre-wrap break-all max-h-96 overflow-y-auto">
{JSON.stringify(live, null, 2)}
              </pre>
            </details>
          )}
        </div>
      )}
    </div>
  );
}


function KV({ k, v }: { k: string; v: any }) {
  return (
    <div>
      <div className="text-text-dim text-[10px] uppercase tracking-widest">{k}</div>
      <div className="font-mono text-text truncate">{String(v)}</div>
    </div>
  );
}