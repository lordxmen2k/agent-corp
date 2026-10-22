import React, { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, Bot, ChangeRequest, DeliverableVersion, Thread, ThinkingMode } from "../lib/api";
import { BotPortrait } from "../BotPortrait";
import { WorkPanel } from "../components/WorkPanel";

/** How many jobs one page of the list holds. The rest are the archive. */
const PAGE_SIZE = 20;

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
  // The job list is paged: page 0 is the 20 most recent (pinned jobs
  // sort to the top of it), and the rest are the archive, a page at a
  // time. 231 jobs in one scrolling list is not a list, it is noise.
  const [archivePage, setArchivePage] = useState(0);
  const [total, setTotal] = useState(0);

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

  // Same trick for the archive page: the 4 s poll is defined once, so
  // it would otherwise keep fetching page 0 after the user turned the
  // page.
  const archivePageRef = React.useRef(0);
  React.useEffect(() => {
    archivePageRef.current = archivePage;
  }, [archivePage]);

  const togglePin = async (t: Thread) => {
    const next = !t.pinned;
    setThreads((cur) => cur.map((x) => (x.id === t.id ? { ...x, pinned: next } : x)));
    try {
      await api.patchThread(t.id, { pinned: next } as any);
    } catch (e: any) {
      setThreads((cur) => cur.map((x) => (x.id === t.id ? { ...x, pinned: !next } : x)));
      setErr(String(e));
    }
  };

  const refresh = async () => {
    try {
      const [t, b] = await Promise.all([
        api.listThreads({ limit: PAGE_SIZE, offset: archivePageRef.current * PAGE_SIZE }),
        api.listBots(),
      ]);
      setThreads(t.threads);
      setTotal(t.total);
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

  // Turning the page fetches that page immediately rather than waiting
  // for the next poll tick.
  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [archivePage]);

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
    // Pinned jobs first, then most recent. The API already orders the
    // list that way -- `pinned DESC, updated_at DESC` -- and the
    // pagination is built on that order, so sorting by updated_at
    // alone here THREW THE PINNING AWAY: a pinned job stayed on top
    // only until the next job arrived, and then it sank back into the
    // list. Keep the API's order.
    return list.sort((a, b) => {
      const ap = a.pinned ? 1 : 0;
      const bp = b.pinned ? 1 : 0;
      if (ap !== bp) return bp - ap;
      return b.updated_at - a.updated_at;
    });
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
              <div
                key={t.id}
                className={[
                  "px-5 py-3 border-b border-[var(--border)] transition-colors",
                  selected === t.id ? "bg-accent-soft" : "hover:bg-card",
                ].join(" ")}
              >
                <button
                  onClick={() => selectThread(t.id)}
                  className="w-full text-left"
                >
                  <div className="flex items-center gap-2">
                    {t.pinned && (
                      <span className="text-amber text-[11px] leading-none" title="Pinned">★</span>
                    )}
                    {bot && <BotPortrait role={bot.name} size={20} />}
                    <span className="font-medium text-sm truncate flex-1">{t.title}</span>
                    <span className={`text-[10px] uppercase tracking-widest ${lh.tone}`}>{lh.label}</span>
                  </div>
                </button>
                <div className="flex items-center justify-between mt-1 text-[11px] text-text-dim">
                  <span className="truncate">{bot?.name || "Unassigned"}</span>
                  <div className="flex items-center gap-2">
                    <span>{timeAgo(t.updated_at)}</span>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        togglePin(t);
                      }}
                      className="text-text-dim hover:text-amber leading-none"
                      title={t.pinned ? "Unpin" : "Pin to the top of the list"}
                      aria-label={t.pinned ? "Unpin job" : "Pin job"}
                    >
                      {t.pinned ? "★" : "☆"}
                    </button>
                  </div>
                </div>
              </div>
            );
          })}

          {/* The list is paged. Page 1 is the 20 most recent (pinned
              jobs sort to the top of it); the rest live in the archive
              and are reachable a page at a time. */}
          <div className="px-5 py-3 flex items-center justify-between text-[11px] text-text-dim">
            <span>
              {total > 0 ? `Showing ${sortedThreads.length} of ${total} jobs` : "No jobs yet"}
            </span>
            <div className="flex items-center gap-1">
              <button
                onClick={() => setArchivePage((p) => Math.max(0, p - 1))}
                disabled={archivePage === 0}
                className="px-2 py-1 rounded border border-[var(--border)] disabled:opacity-30 hover:bg-card"
              >
                ‹
              </button>
              <span className="px-1">
                {archivePage === 0 ? "Latest 20" : `Archive ${archivePage + 1}`}
              </span>
              <button
                onClick={() => setArchivePage((p) => p + 1)}
                disabled={(archivePage + 1) * PAGE_SIZE >= total}
                className="px-2 py-1 rounded border border-[var(--border)] disabled:opacity-30 hover:bg-card"
              >
                ›
              </button>
            </div>
          </div>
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
  const [crewCount, setCrewCount] = useState(0);
  const [pinned, setPinned] = useState(!!thread.pinned);
  const [releasing, setReleasing] = useState(false);
  // v2.2.78: the CHANGES area.
  const [changes, setChanges] = useState<ChangeRequest[]>([]);
  const [versions, setVersions] = useState<DeliverableVersion[]>([]);
  const [changeText, setChangeText] = useState("");
  const [changeKind, setChangeKind] = useState<"change" | "question">("change");
  const [sendingChange, setSendingChange] = useState(false);
  const [changeErr, setChangeErr] = useState<string | null>(null);

  // Load the changes area whenever the job's state moves. The kernel
  // is the source of truth: this panel is a view of it.
  const changeKey = `${thread.id}:${thread.state}:${live?.state || ""}`;
  useEffect(() => {
    let cancelled = false;
    api
      .threadChanges(thread.id)
      .then((r) => {
        if (cancelled) return;
        setChanges(r.changes || []);
        setVersions(r.versions || []);
      })
      .catch(() => {
        // A thread with no job yet has no changes. That is not an error
        // worth showing the customer.
        if (!cancelled) {
          setChanges([]);
          setVersions([]);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [changeKey]);

  const bot_ = bots.find((b) => thread.assigned_bots.includes(b.id));
  const hs = humanState(thread, live);

  // A job can be parked waiting for a human: the Report Writer's card
  // requires sign-off, or the quality-budget gate refused to ship it
  // unattended. Releasing it used to mean calling the company
  // runtime's API by hand.
  const needsRelease =
    thread.state === "awaiting_user" ||
    (live && /awaiting_user_approval/.test(String(live.state || "")));

  // The legacy company that ran this job. The thread carries it in
  // assigned_bots as "legacy:<company_id>"; the live view knows it too.
  const companyId =
    (live && (live as any).legacy_company_id) ||
    (thread.assigned_bots.find((b) => b.startsWith("legacy:")) || "").replace(
      /^legacy:/,
      "",
    );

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

  const togglePin = async () => {
    const next = !pinned;
    setPinned(next); // optimistic; the list refetch is the source of truth
    try {
      await api.patchThread(thread.id, { pinned: next } as any);
    } catch (e: any) {
      setPinned(!next);
      setErr(String(e));
    }
  };

  // v2.2.78: ask for a change on a finished job -- or ask a question
  // about it. The kernel decides what happens; this sends the request
  // and shows what came back.
  const sendChange = async () => {
    const text = changeText.trim();
    if (!text) return;
    setSendingChange(true);
    setChangeErr(null);
    try {
      await api.createThreadChange(thread.id, { text, kind: changeKind });
      setChangeText("");
      await refresh();
      const r = await api.threadChanges(thread.id);
      setChanges(r.changes || []);
      setVersions(r.versions || []);
    } catch (e: any) {
      setChangeErr(String(e));
    } finally {
      setSendingChange(false);
    }
  };

  // The last mile. A job can be parked waiting for a human -- the
  // quality-budget gate escalated it, or an agent asked for a
  // decision. Releasing it used to mean calling the company
  // runtime's API by hand, which is exactly the kind of thing an
  // operator should never have to know. The control plane does it in
  // one call; this is the button.
  const release = async () => {
    setReleasing(true);
    setErr(null);
    try {
      await api.releaseThread(thread.id, { state: "delivered" });
      await refresh();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setReleasing(false);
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
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-2xl font-semibold tracking-tight">{thread.title}</h2>
          <p className="text-sm text-text-muted mt-1.5">{hs.sub}</p>
        </div>
        <button
          onClick={togglePin}
          className="btn shrink-0"
          title={pinned ? "Unpin this job" : "Pin this job to the top of the list"}
          aria-pressed={pinned}
        >
          {pinned ? "★ Pinned" : "☆ Pin"}
        </button>
      </div>

      {/* Live work: the whole crew on this job and what they are saying
          to each other. This is the panel the "I only see the Chief of
          Staff" complaint was about, so it sits directly under the
          title -- above the brief, because it is the live answer to
          "what is happening right now". */}
      <div className="mt-5">
        <WorkPanel threadId={thread.id} threadState={thread.state} onCrew={setCrewCount} />
      </div>

      {/* The v2 bot. Only shown when there is no legacy crew to show --
          otherwise it is the one opaque card the live panel replaces. */}
      {bot_ && crewCount === 0 && (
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
            {live.manifest && Number(live.manifest.file_count || 0) > 0 && (
              <span className="ml-2 normal-case tracking-normal text-text-dim">
                — {live.manifest.file_count} file
                {Number(live.manifest.file_count) === 1 ? "" : "s"} in the package
              </span>
            )}
            {hs.label !== "Done" && (
              <span className="ml-2 normal-case tracking-normal text-text-dim">
                — runtime state still catching up
              </span>
            )}
          </div>
          {/* v2.2.55: ONE archive, one click. The individual files stay
              downloadable below and are the contract -- a corrupt archive
              costs a click, not the work. So the archive is a
              convenience, never the only way to get the deliverable. */}
          {live.package && (
            <div className="mb-2 flex items-center gap-3 rounded-lg border border-accent/40 bg-accent/10 px-3 py-2">
              <span className="text-xs text-text-muted flex-1 font-mono truncate">
                {live.package.name}
                <span className="ml-2 text-text-dim">
                  {Math.ceil(Number(live.package.bytes || 0) / 1024)} KB
                </span>
              </span>
              <a
                href={api.deliverableUrl(companyId, live.package.path)}
                download={live.package.name}
                className="px-2 py-1 rounded text-[10px] font-mono bg-accent/20 text-accent hover:bg-accent/30 border border-accent/40"
                title={`Download every file as ${live.package.name}`}
              >
                Download all
              </a>
            </div>
          )}
          <div className="space-y-2">
            {live.deliverables
              .filter((f: any) => !/\.(zip|tar|tar\.gz|tgz|manifest\.json)$/i.test(String(f.name || "")))
              .map((f: any) => (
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

      {/* v2.2.78: THE CHANGES AREA.
          A job that has shipped can still be changed. The customer
          asks here instead of opening a new job from scratch; the
          kernel produces the next version of the deliverable, and the
          version they already have stays downloadable. */}
      {live?.legacy_job_id && (
        <div className="mt-6">
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">
            Changes
            {versions.length > 1 && (
              <span className="ml-2 normal-case tracking-normal text-text-dim">
                — {versions.length} versions
              </span>
            )}
          </div>

          {/* the versions: the live one, and the ones the customer
              already has. The old ones stay downloadable -- a change
              must never cost the customer what they already got. */}
          {versions.length > 1 && (
            <div className="mb-3 space-y-1">
              {versions
                .slice()
                .reverse()
                .map((v) => (
                  <div
                    key={v.version}
                    className="flex items-center gap-2 text-[11px] text-text-dim"
                  >
                    <span className="font-mono text-text-muted">
                      v{v.version}
                    </span>
                    <span>
                      {v.live ? "current" : "superseded"} ·{" "}
                      {v.files.length} file{v.files.length === 1 ? "" : "s"}
                    </span>
                  </div>
                ))}
            </div>
          )}

          {/* what the customer asked for */}
          {changes.length > 0 && (
            <div className="mb-3 space-y-2">
              {changes.map((c) => (
                <div
                  key={c.id}
                  className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2"
                >
                  <div className="flex items-center gap-2 mb-1">
                    <span className="text-[10px] uppercase tracking-wider text-text-muted">
                      {c.kind === "question" ? "Question" : "Change"}
                    </span>
                    <span className="text-[10px] text-text-dim font-mono">
                      {c.status}
                      {c.version > 0 && c.kind === "change"
                        ? ` · v${c.version}`
                        : ""}
                    </span>
                  </div>
                  <div className="text-sm text-text whitespace-pre-wrap break-words">
                    {c.text}
                  </div>
                  {c.answer && (
                    <div className="mt-2 pl-2 border-l-2 border-accent/40 text-sm text-text-muted whitespace-pre-wrap break-words">
                      {c.answer}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          {/* the ask */}
          <div className="rounded-lg border border-[var(--border)] bg-bg-elev p-3">
            <textarea
              value={changeText}
              onChange={(e) => setChangeText(e.target.value)}
              rows={3}
              placeholder={
                changeKind === "question"
                  ? "Ask a question about this job…"
                  : "Describe what you want changed…"
              }
              className="w-full rounded bg-bg border border-[var(--border)] px-2 py-1.5 text-sm font-mono resize-y"
            />
            <div className="mt-2 flex items-center gap-2">
              <button
                onClick={() => setChangeKind(changeKind === "change" ? "question" : "change")}
                className="px-2 py-1 rounded text-[10px] font-mono bg-bg-elev text-text-dim hover:text-text border border-[var(--border)]"
                title="A change produces the next version of the deliverable. A question is answered and leaves the deliverable alone."
              >
                {changeKind === "change" ? "Change" : "Question"}
              </button>
              <button
                disabled={sendingChange || !changeText.trim()}
                onClick={sendChange}
                className="px-3 py-1 rounded text-[11px] font-medium bg-accent text-bg hover:bg-accent/90 disabled:opacity-50"
              >
                {sendingChange
                  ? "Sending…"
                  : changeKind === "question"
                    ? "Ask"
                    : "Request a change"}
              </button>
              {changeErr && (
                <span className="text-[11px] text-danger truncate">
                  {changeErr}
                </span>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Actions */}
      <div className="mt-6 flex flex-wrap items-center gap-2">
        {needsRelease && (
          <button
            disabled={releasing}
            onClick={release}
            className="px-4 py-2 rounded-md bg-amber text-bg font-medium text-sm hover:bg-amber/90 disabled:opacity-50"
            title="Approve this job and ship it"
          >
            {releasing ? "Releasing…" : "Approve & ship"}
          </button>
        )}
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