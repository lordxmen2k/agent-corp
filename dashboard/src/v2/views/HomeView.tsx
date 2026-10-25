import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, Bot, Thread, ThinkingMode, Skill, Approval } from "../lib/api";
import { BotPortrait } from "../BotPortrait";

const QUICK_PROMPTS = [
  { icon: "✍", title: "Write a blog post", brief: "Write a 600-word blog post intro about [topic]. Audience: [who]. Tone: honest, no hype." },
  { icon: "∑", title: "Summarize a topic", brief: "Summarize [topic] in 5 bullet points with a 1-paragraph executive summary. Cite primary sources." },
  { icon: "</>", title: "Write a Python script", brief: "Write a Python 3.12 script that [does what]. Include type hints, a docstring, and a self-test. Save it as a .py file." },
  { icon: "✓", title: "Verify a deliverable", brief: "Review the deliverable in workspace/. Check the spec compliance, surface any issues, and report a pass/revise/fail verdict." },
  { icon: "⊕", title: "Stitch reports", brief: "Combine the reports from the previous threads in this workspace into a single executive summary. Preserve the strongest content; don't add new claims." },
];

const THINKING_HUMAN: Record<ThinkingMode | "auto", { label: string; help: string }> = {
  auto:   { label: "Balanced",  help: "Model decides when to think. Cheapest and usually right." },
  always: { label: "Thorough",  help: "Always think before answering. Slower, more accurate." },
  off:    { label: "Quick",     help: "No thinking. Cheapest and fastest; only for simple tasks." },
};

function timeAgo(t: number): string {
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

function humanState(thread: Thread): { label: string; tone: "ok" | "wait" | "warn" } {
  if (thread.state === "done") return { label: "Done", tone: "ok" };
  if (thread.state === "awaiting_user") return { label: "Waiting on you", tone: "warn" };
  // v2.2.145: a PARKED job is waiting on the provider's plan window,
  // not on the customer. It gets its own label so the home screen
  // does not claim the customer has something to answer.
  if (thread.state === "parked") return { label: "Parked", tone: "warn" };
  if (thread.state === "abandoned") return { label: "Abandoned", tone: "warn" };
  // live status: looking at thread.live.state gives the most recent task event
  const live = (thread as any).live;
  if (live && live.state === "declined") return { label: "Declined", tone: "warn" };
  if (live && live.state === "delivered") return { label: "Done", tone: "ok" };
  if (live && live.state === "failed") return { label: "Failed", tone: "warn" };
  return { label: "Working on it", tone: "wait" };
}

function describeLiveAction(thread: Thread): string {
  // Convert a status message like {"action":"calling_tool","note":"iteration 2","task_id":"..."}
  // into a sentence the user can read.
  const live = (thread as any).live;
  const last = live?.last_message?.body;
  if (!last) return "";
  if (thread.state === "done") return "Finished.";
  if (last.action === "received event") return "Picking this up...";
  if (last.action === "thinking") return "Thinking about it...";
  if (last.action === "calling_tool") return `Working on it (step ${last.note?.replace(/\D/g, "") || "..."})`;
  if (last.action === "talking") return "Drafting a response...";
  if (last.action === "waiting") return `Paused: ${last.note || "..."}`;
  return last.action;
}

export function HomeView() {
  const [bots, setBots] = useState<Bot[]>([]);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [brief, setBrief] = useState("");
  const [assignedTo, setAssignedTo] = useState<string>("");  // "" = Chief of Staff auto-route
  const [thinking, setThinking] = useState<ThinkingMode | "auto">("auto");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [skills, setSkills] = useState<Skill[]>([]);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [approvingId, setApprovingId] = useState<string | null>(null);
  const nav = useNavigate();

  const refresh = async () => {
    try {
      const [t, b, sk, ap] = await Promise.all([
        api.listThreads(),
        api.listBots(),
        api.listSkills(),
        api.listApprovals("pending"),
      ]);
      // Sort threads by updated_at desc, take latest 12
      const sorted = [...t.threads].sort((a, b) => b.updated_at - a.updated_at).slice(0, 12);
      // Hydrate live state for the 6 most recent
      const hydrated = await Promise.all(
        sorted.slice(0, 6).map(async (th) => {
          try {
            const live = await api.threadLive(th.id);
            return { ...th, live };
          } catch {
            return th;
          }
        })
      );
      setThreads(hydrated.concat(sorted.slice(6)));
      setBots(b.bots);
      setSkills(sk.skills);
      setApprovals(ap.approvals);
    } catch (e: any) {
      setErr(String(e));
    }
  };

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 6000);
    return () => clearInterval(t);
  }, []);

  const runSkillNow = async (skill: Skill) => {
    setBusy(true);
    setErr(null);
    try {
      const r = await api.runSkill(skill.id, { title: `Run: ${skill.name}` });
      try { await api.dispatchThread(r.thread_id); } catch {}
      refresh();
      nav("/v2/work?thread=" + r.thread_id);
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const decide = async (id: string, ok: boolean) => {
    setApprovingId(id);
    setErr(null);
    try {
      if (ok) await api.approveRequest(id);
      else await api.denyRequest(id);
      await refresh();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setApprovingId(null);
    }
  };

  const submit = async () => {
    const text = brief.trim();
    if (!text) {
      setErr("Tell your Team what to do");
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      // First sentence as the title; everything as the brief
      const firstSentence = text.split(/[.\n!?]/, 1)[0].trim().slice(0, 120);
      const title = firstSentence || text.slice(0, 80);
      const body: any = { title, brief: text };
      if (assignedTo) body.assigned_bots = [assignedTo];
      if (thinking !== "auto") body.thinking_mode_override = thinking;
      const r = await api.openThread(body);
      // Auto-dispatch
      try {
        await api.dispatchThread(r.id);
      } catch (e) {
        // dispatch can fail (no legacy company up yet) — user can retry from Work
      }
      setBrief("");
      nav("/v2/work?thread=" + r.id);
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      submit();
    }
  };

  const active = threads.filter((t) => t.state === "open" || t.state === "awaiting_bot");
  // v2.2.145: a PARKED job belongs here too. It is not running and it
  // is not finished -- it is waiting on the provider's plan window, and
  // a job that waits for nothing is a job the customer never hears
  // about again.
  const recent = threads.filter((t) => t.state === "done" || t.state === "awaiting_user" || t.state === "parked" || t.state === "abandoned").slice(0, 6);
  const chief = bots.find((b) => b.kind === "chief_of_staff");
  const workerBots = bots.filter((b) => b.kind === "worker");

  return (
    <div className="h-full overflow-y-auto">
      <div className="max-w-4xl mx-auto px-6 py-10">
        {/* Pending approvals banner — surfaces at the very top so the
            user sees it before anything else. Friendly copy. */}
        {approvals.length > 0 && (
          <div className="mb-5 rounded-xl border border-amber/40 bg-amber/10 p-3">
            <div className="flex items-center gap-2 mb-2">
              <span className="text-amber">⚠</span>
              <span className="text-sm font-medium">
                {approvals.length === 1
                  ? "1 task needs your okay"
                  : `${approvals.length} tasks need your okay`}
              </span>
            </div>
            <div className="space-y-2">
              {approvals.slice(0, 4).map((a) => (
                <div key={a.id} className="rounded-lg border border-amber/30 bg-bg p-3 flex items-start gap-3">
                  <div className="flex-1 min-w-0">
                    <div className="text-sm font-medium">
                      {a.summary || `Bot wants to: ${a.action}`}
                    </div>
                    <div className="text-xs text-text-muted mt-0.5">
                      risk: {a.risk} · {timeAgo(a.created_at)}
                      {a.thread_id && (
                        <>
                          {" · "}
                          <Link to={`/v2/work?thread=${a.thread_id}`} className="underline hover:text-text">
                            open thread
                          </Link>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="flex gap-1.5 shrink-0">
                    <button
                      onClick={() => decide(a.id, true)}
                      disabled={approvingId === a.id}
                      className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium hover:bg-accent/90 disabled:opacity-50"
                    >
                      {approvingId === a.id ? "…" : "Approve"}
                    </button>
                    <button
                      onClick={() => decide(a.id, false)}
                      disabled={approvingId === a.id}
                      className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted hover:text-text text-xs disabled:opacity-50"
                    >
                      Deny
                    </button>
                  </div>
                </div>
              ))}
              {approvals.length > 4 && (
                <div className="text-xs text-text-muted text-center">
                  +{approvals.length - 4} more. View all on Work.
                </div>
              )}
            </div>
          </div>
        )}

        {/* Hero / submit box */}
        <div className="mb-2 text-text-muted text-xs uppercase tracking-widest">New work</div>
        <h1 className="text-3xl font-semibold tracking-tight mb-6">What would you like done?</h1>

        <div className="rounded-2xl border border-[var(--border)] bg-card p-5 mb-4">
          <textarea
            value={brief}
            onChange={(e) => setBrief(e.target.value)}
            onKeyDown={onKeyDown}
            rows={5}
            placeholder="Tell your Team what to do. The more specific you are, the better the result. E.g. 'Write a 600-word blog intro for our new HVAC monitoring product. Audience: plant managers at mid-size factories. Tone: matter-of-fact, no marketing fluff.'"
            className="w-full bg-transparent text-text placeholder:text-[#6B7280] focus:outline-none resize-y text-base leading-relaxed"
            autoFocus
          />
          <div className="flex items-center justify-between mt-3 pt-3 border-t border-[var(--border)]">
            <div className="flex items-center gap-3 text-xs text-text-muted">
              <span>Press <kbd className="px-1.5 py-0.5 rounded bg-bg-elev border border-[var(--border)] text-text font-mono">⌘</kbd> <kbd className="px-1.5 py-0.5 rounded bg-bg-elev border border-[var(--border)] text-text font-mono">↵</kbd> to send</span>
            </div>
            <button
              onClick={submit}
              disabled={busy || !brief.trim()}
              className="px-5 py-2 rounded-lg bg-accent text-bg font-medium text-sm hover:bg-accent/90 disabled:opacity-50 transition-colors"
            >
              {busy ? "Sending…" : "Send to Team →"}
            </button>
          </div>
        </div>

        {err && <div className="mb-4 text-danger text-sm">{err}</div>}

        {/* Assign + thinking */}
        <div className="grid grid-cols-2 gap-3 mb-8">
          <div>
            <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">Assign to</div>
            <select
              value={assignedTo}
              onChange={(e) => setAssignedTo(e.target.value)}
              className="rounded-md px-3 py-2 text-sm focus:outline-none w-full"
            >
              <option value="">
                {chief ? `${chief.name} (auto-route)` : "Auto-route"}
              </option>
              {workerBots.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name} — {b.tagline}
                </option>
              ))}
            </select>
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">How thorough</div>
            <div className="flex gap-1.5">
              {(["auto", "always", "off"] as const).map((m) => (
                <button
                  key={m}
                  onClick={() => setThinking(m)}
                  title={THINKING_HUMAN[m].help}
                  className={[
                    "flex-1 rounded-md px-3 py-2 text-sm border transition-colors",
                    thinking === m
                      ? "border-accent/60 bg-accent-soft text-accent"
                      : "border-[var(--border)] bg-card text-text-muted hover:text-text",
                  ].join(" ")}
                >
                  {THINKING_HUMAN[m].label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Quick prompts */}
        <div className="mb-10">
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-2">Quick prompts</div>
          <div className="grid grid-cols-5 gap-2">
            {QUICK_PROMPTS.map((q) => (
              <button
                key={q.title}
                onClick={() => setBrief(q.brief)}
                className="text-left rounded-lg border border-[var(--border)] bg-card p-3 hover:border-accent/40 hover:bg-card-hover transition-colors"
              >
                <div className="text-lg mb-1">{q.icon}</div>
                <div className="text-xs font-medium leading-snug">{q.title}</div>
              </button>
            ))}
          </div>
        </div>

        {/* Skills — reusable one-click workflows. */}
        {skills.length > 0 && (
          <div className="mb-10">
            <div className="flex items-center justify-between mb-2">
              <div>
                <div className="text-[10px] uppercase tracking-widest text-text-muted">Skills</div>
                <div className="text-xs text-text-muted mt-0.5">Reusable workflows. One click runs them.</div>
              </div>
            </div>
            <div className="grid grid-cols-3 gap-2">
              {skills.slice(0, 6).map((sk) => (
                <button
                  key={sk.id}
                  onClick={() => runSkillNow(sk)}
                  disabled={busy}
                  className="text-left rounded-lg border border-[var(--border)] bg-card p-3 hover:border-accent/40 hover:bg-card-hover transition-colors disabled:opacity-50"
                >
                  <div className="text-sm font-medium leading-snug mb-1">{sk.name}</div>
                  <div className="text-xs text-text-muted line-clamp-2">{sk.outcome || sk.description}</div>
                  {sk.requires_approval_for.length > 0 && (
                    <div className="text-[10px] text-amber mt-1">requires approval</div>
                  )}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Active */}
        {active.length > 0 && (
          <div className="mb-8">
            <div className="flex items-center justify-between mb-3">
              <h2 className="text-lg font-semibold tracking-tight">In progress</h2>
              <Link to="/v2/work" className="text-xs text-text-muted hover:text-text">View all →</Link>
            </div>
            <div className="grid grid-cols-2 gap-3">
              {active.map((t) => {
                const bot = bots.find((b) => t.assigned_bots.includes(b.id));
                const st = humanState(t);
                const toneCls = st.tone === "ok" ? "text-accent" : st.tone === "warn" ? "text-amber" : "text-cyan";
                return (
                  <Link
                    key={t.id}
                    to={`/v2/work?thread=${t.id}`}
                    className="rounded-lg border border-[var(--border)] bg-card p-3 hover:border-accent/40 transition-colors"
                  >
                    <div className="flex items-start gap-3">
                      {bot && <BotPortrait role={bot.name} size={36} />}
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2 mb-1">
                          <span className={`inline-block w-1.5 h-1.5 rounded-full ${toneCls} bg-current`} />
                          <span className={`text-[10px] uppercase tracking-widest ${toneCls}`}>{st.label}</span>
                          <span className="text-[10px] text-text-dim">· {timeAgo(t.updated_at)}</span>
                        </div>
                        <div className="text-sm font-medium truncate">{t.title}</div>
                        <div className="text-xs text-text-muted mt-0.5 line-clamp-2">
                          {describeLiveAction(t) || (t.brief ? t.brief.slice(0, 120) : "")}
                        </div>
                      </div>
                    </div>
                  </Link>
                );
              })}
            </div>
          </div>
        )}

        {/* Recent */}
        {recent.length > 0 && (
          <div>
            <div className="flex items-center justify-between mb-3">
              <h2 className="text-lg font-semibold tracking-tight">Recent</h2>
              <Link to="/v2/work" className="text-xs text-text-muted hover:text-text">View all →</Link>
            </div>
            <div className="space-y-2">
              {recent.map((t) => {
                const bot = bots.find((b) => t.assigned_bots.includes(b.id));
                const st = humanState(t);
                return (
                  <Link
                    key={t.id}
                    to={`/v2/work?thread=${t.id}`}
                    className="block rounded-lg border border-[var(--border)] bg-card p-3 hover:border-accent/40 transition-colors"
                  >
                    <div className="flex items-center gap-3">
                      {bot && <BotPortrait role={bot.name} size={32} />}
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-medium truncate">{t.title}</span>
                          <span className="text-[10px] text-text-dim">· {timeAgo(t.updated_at)}</span>
                        </div>
                        <div className="text-xs text-text-muted truncate">
                          {bot?.name || "Team"} · {st.label}
                        </div>
                      </div>
                    </div>
                  </Link>
                );
              })}
            </div>
          </div>
        )}

        {threads.length === 0 && (
          <div className="rounded-2xl border border-dashed border-[var(--border)] p-10 text-center">
            <div className="text-4xl mb-2">✨</div>
            <div className="text-sm text-text-muted">
              Nothing yet. Type a brief above and your Team will get to work.
            </div>
          </div>
        )}
      </div>
    </div>
  );
}