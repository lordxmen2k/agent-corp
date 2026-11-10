/** The live "who is working on this right now" panel.
 *
 * A thread used to show one opaque bot doing something. The user asked
 * to see the whole crew: every agent involved in the job, what each one
 * is doing, and what they are saying to each other.
 *
 * All of it comes from one endpoint, /threads/{id}/activity, which
 * reconstructs the crew and the conversation from the legacy bus. Nothing
 * here is inferred from the thread state.
 *
 * And the panel must not say a job was SILENT when it was not.
 *
 * v2.2.275. For every finished job it used to read:
 *
 *   "Nothing has been said on this job yet."
 *
 * That was a lie. The conversation WAS there -- the company's message
 * log is ROTATED, so the old messages are gone and the endpoint cannot
 * find them any more. The work is still here; the conversation is not.
 * "We cannot show you the conversation" and "nobody said anything" are
 * different facts, and the customer has to be told the true one.
 *
 * So the server says what happened, in its own words:
 *
 *   "This job's conversation is older than the message log the product
 *    keeps. The work is still here."
 *
 * and that NOTE is what the panel shows instead of the false line --
 * in the conversation, in the log, and above a feed that is only
 * partly there. When there is no note and no messages, the old line
 * stays: then the job really was silent.
 */
import React, { useEffect, useRef, useState } from "react";
import { api, ActivityAgent, ActivityLogRow, ActivityMessage, ThreadActivity } from "../lib/api";
import { BotPortrait } from "../BotPortrait";
import { StreamPanel, isWriting } from "./StreamPanel";

/** How often to refresh while the job is still in flight. */
const LIVE_POLL_MS = 4000;

/**
 * How often to refresh while an answer is being written. The text
 * arrives in pieces, so a slow poll would make it look like nothing is
 * happening.
 */
const WRITING_POLL_MS = 1000;

/** States that mean nothing more is going to happen. */
const FINISHED = ["done", "failed", "abandoned"];

function timeAgo(t: number): string {
  if (!t) return "";
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

function clock(t: number): string {
  if (!t) return "";
  const d = new Date(t * 1000);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** What this agent is doing, in a few words. */
function activityLine(a: ActivityAgent): string {
  if (a.subtask_state === "running") return "writing";
  if (a.subtask_state === "in_qc") return "under review";
  if (a.subtask_state === "passed") return `delivered${a.revision_count ? ` (rev ${a.revision_count})` : ""}`;
  if (a.subtask_state === "failed") return "rejected";
  if (a.subtask_state === "superseded") return "replaced by a revision";
  if (a.state === "active") return "working";
  if (a.state === "done") return "finished";
  if (a.state === "blocked") return "blocked";
  return "waiting";
}

const DOT: Record<string, string> = {
  active: "dot-active",
  working: "dot-active",
  idle: "dot-idle",
  done: "dot-idle",
  blocked: "dot-idle",
};

const PILL: Record<string, string> = {
  active: "pill-success",
  working: "pill-success",
  idle: "",
  done: "pill-violet",
  blocked: "pill-danger",
};

function AgentChip({ agent }: { agent: ActivityAgent }) {
  return (
    <div className="flex items-center gap-2.5 pr-4" title={`${agent.role} — ${activityLine(agent)}`}>
      <div className="relative shrink-0">
        <BotPortrait role={agent.role} size={40} />
        <span
          className={`absolute -bottom-0.5 -right-0.5 w-2.5 h-2.5 rounded-full border-2 border-[var(--card)] ${
            DOT[agent.state] || "dot-idle"
          }`}
        />
      </div>
      <div className="min-w-0">
        <div className="text-[13px] leading-tight text-[var(--text)] font-medium truncate">{agent.role}</div>
        <div className="text-[11px] leading-tight text-[var(--text-dim)] truncate">
          {activityLine(agent)}
          {agent.last_at ? ` · ${timeAgo(agent.last_at)}` : ""}
        </div>
      </div>
    </div>
  );
}

/**
 * How many characters of a message are shown before it is collapsed.
 *
 * v2.2.168. The message is NOT cut -- the whole text is here -- it is
 * only FOLDED, and the reader can open it. A conversation that is cut
 * off with no button is a conversation the customer cannot read.
 */
const COLLAPSE_AT = 420;

/** One message in the conversation, written out so a person can read it. */
function FeedRow({ m }: { m: ActivityMessage }) {
  const [expanded, setExpanded] = useState(false);
  const full = (m.text ?? m.summary ?? "").trim();
  const long = full.length > COLLAPSE_AT;
  const shown = !long || expanded ? full : full.slice(0, COLLAPSE_AT).trimEnd();
  return (
    <div className="flex gap-3 py-2.5 border-b border-[var(--border)] last:border-0">
      <span className="mono shrink-0 w-10 pt-0.5">{clock(m.at)}</span>
      <div className="flex items-center gap-1.5 shrink-0">
        <BotPortrait role={m.from} size={18} />
        <span className="text-[11px] text-[var(--text-dim)]">&rarr;</span>
        <BotPortrait role={m.to} size={18} />
      </div>
      <div className="min-w-0 flex-1">
        <div className="text-[11px] text-[var(--text-muted)]">
          <span className="text-[var(--text)]">{m.from}</span>
          <span className="text-[var(--text-dim)]"> to </span>
          <span className="text-[var(--text)]">{m.to}</span>
          {m.kind && m.kind !== "response" && (
            <span className="text-[var(--text-dim)]"> · {m.kind.replace(/_/g, " ")}</span>
          )}
        </div>
        <div className="text-[13px] text-[var(--text)] leading-snug break-words whitespace-pre-wrap">
          {shown}
        </div>
        {long && (
          <button
            onClick={() => setExpanded((v) => !v)}
            className="text-[11px] text-[var(--accent)] hover:underline mt-0.5"
          >
            {expanded ? "Show less" : `Show more (${full.length - COLLAPSE_AT} more characters)`}
          </button>
        )}
        {m.text_truncated && (
          <div className="text-[11px] text-[var(--text-dim)] mt-0.5">
            this message was longer than the panel keeps -- the rest is not shown
          </div>
        )}
      </div>
    </div>
  );
}

/**
 * One row of the DETAILED LOG.
 *
 * v2.2.168. Every message on the bus, including the telemetry the
 * conversation leaves out -- which tool was called, with what
 * arguments, at what moment. That is what a person reads when they
 * want to know EXACTLY what happened.
 */
function LogRow({ r }: { r: ActivityLogRow }) {
  return (
    <div className="flex gap-3 py-1.5 border-b border-[var(--border)] last:border-0 mono text-[11px]">
      <span className="shrink-0 w-10 text-[var(--text-dim)]">{clock(r.at)}</span>
      <span className="shrink-0 w-28 text-[var(--text-muted)] truncate">{r.kind}</span>
      <span className="shrink-0 w-40 text-[var(--text-dim)] truncate">
        {r.from} &rarr; {r.to}
      </span>
      <span className="min-w-0 flex-1 text-[var(--text)] break-words">
        {r.tool ? <span className="text-[var(--accent)]">{r.tool}</span> : null}
        {r.tool && r.args ? " " : null}
        {r.args || r.summary}
      </span>
    </div>
  );
}

/**
 * The server's note about the conversation.
 *
 * v2.2.275. The message log is rotated, so an old job's conversation
 * cannot be read any more. The server says so in its own words, and
 * this is that sentence -- drawn as a small line above the feed, in
 * the muted style the panel already uses for secondary text.
 */
function ActivityNote({ note }: { note: string }) {
  return (
    <div className="text-[11px] text-[var(--text-dim)] mt-1 mb-2 break-words">
      {note}
    </div>
  );
}

/**
 * What a feed says when there is nothing in it.
 *
 * The NOTE wins: the server knows why the conversation is not there,
 * and its sentence is more useful than anything this panel could
 * write. Without a note the old line stays -- a job that really was
 * silent.
 *
 * The one exception is a response that says the conversation could
 * NOT be read (`conversation_available: false`) and carries no note:
 * then "nothing has been said" would be a lie, so the panel says the
 * history could not be read instead.
 */
export function emptyFeedText(opts: {
  note?: string;
  /** The line that is true when the job really was silent. */
  empty: string;
  /** The line for a history that could not be read. */
  unreadable?: string;
  conversationAvailable?: boolean;
}): string {
  const note = (opts.note || "").trim();
  if (note) return note;
  if (opts.conversationAvailable === false) {
    return opts.unreadable || "This job's conversation could not be read in full.";
  }
  return opts.empty;
}

/**
 * The feed: the conversation, or the detailed log.
 *
 * v2.2.275. It is a component of its own so that what it SAYS can be
 * read without a running job: the rules here are the point, and they
 * have to be testable.
 */
export function ActivityFeed({
  data,
  tab,
}: {
  data: ThreadActivity;
  tab: "conversation" | "log";
}) {
  const note = (data.note || "").trim();
  const messages = data.messages || [];
  const log = data.log || [];

  if (tab === "conversation") {
    if (messages.length === 0) {
      return (
        <div className="px-4 pb-4 text-sm text-[var(--text-dim)]">
          {emptyFeedText({
            note,
            empty: "Nothing has been said on this job yet.",
            conversationAvailable: data.conversation_available,
          })}
        </div>
      );
    }
    return (
      <div className="max-h-96 overflow-y-auto px-4 pb-3">
        {note && <ActivityNote note={note} />}
        {messages.map((m) => (
          <FeedRow key={m.id || `${m.at}-${m.from}-${m.to}`} m={m} />
        ))}
      </div>
    );
  }

  if (log.length === 0) {
    return (
      <div className="px-4 pb-4 text-sm text-[var(--text-dim)]">
        {emptyFeedText({
          note,
          empty: "Nothing has been logged for this job yet.",
          unreadable: "This job's log could not be read in full.",
          conversationAvailable: data.conversation_available,
        })}
      </div>
    );
  }
  return (
    <div className="max-h-96 overflow-y-auto px-4 pb-3">
      {note && <ActivityNote note={note} />}
      {log.map((r) => (
        <LogRow key={r.id || `${r.at}-${r.from}-${r.to}`} r={r} />
      ))}
    </div>
  );
}

export function WorkPanel({
  threadId,
  threadState,
  onCrew,
}: {
  threadId: string;
  threadState: string;
  /** How many agents are on the crew. The parent uses it to decide
   *  whether the single-bot card is still worth showing. */
  onCrew?: (n: number) => void;
}) {
  const [data, setData] = useState<ThreadActivity | null>(null);
  const [error, setError] = useState<string>("");
  const [open, setOpen] = useState(true);
  // v2.2.168. The conversation, or the detailed log. The customer asked
  // for both: the conversation to read like people talking, and the log
  // to show exactly what happened.
  const [tab, setTab] = useState<"conversation" | "log">("conversation");
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    let timer: number | undefined;

    const load = async () => {
      let activity: ThreadActivity | null = null;
      try {
        const a = await api.threadActivity(threadId);
        if (!alive.current) return;
        activity = a;
        setData(a);
        setError("");
        onCrew?.((a.agents || []).length);
      } catch (e: any) {
        if (alive.current) setError(e?.message || "could not load the live crew");
      }
      // Keep polling while the job is in flight; stop when it is done.
      if (alive.current && !FINISHED.includes(threadState)) {
        // While an answer is being written, poll faster: the text
        // arrives in pieces.
        const delay = isWriting(activity?.stream) ? WRITING_POLL_MS : LIVE_POLL_MS;
        timer = window.setTimeout(load, delay);
      }
    };

    load();
    return () => {
      alive.current = false;
      if (timer) window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [threadId, threadState]);

  if (error && !data) {
    return (
      <div className="card p-4">
        <div className="text-sm text-[var(--text-muted)]">Live work is unavailable: {error}</div>
      </div>
    );
  }
  if (!data) {
    return (
      <div className="card p-4">
        <div className="text-sm text-[var(--text-dim)]">Loading the crew…</div>
      </div>
    );
  }

  const agents = data.agents || [];
  const running = !FINISHED.includes(threadState);

  return (
    <div className="card overflow-hidden">
      <button
        className="w-full flex items-center justify-between px-4 py-3 hover:bg-[var(--card-hover)] transition-colors"
        onClick={() => setOpen((v) => !v)}
      >
        <div className="flex items-center gap-2.5">
          <span className="text-sm font-semibold text-[var(--text)]">Live work</span>
          {running && <span className="pill pill-success">running</span>}
          {data.task_state && <span className="pill pill-violet">{data.task_state}</span>}
          <span className="mono">
            {agents.length} agent{agents.length === 1 ? "" : "s"}
          </span>
        </div>
        <span className="text-[var(--text-dim)] text-sm">{open ? "▾" : "▸"}</span>
      </button>

      {open && (
        <div className="border-t border-[var(--border)]">
          <StreamPanel stream={data.stream} />

          {agents.length > 0 ? (
            <div className="flex overflow-x-auto px-4 py-3 gap-1">
              {agents.map((a) => (
                <AgentChip key={a.role} agent={a} />
              ))}
            </div>
          ) : (
            <div className="px-4 py-3 text-sm text-[var(--text-dim)]">
              No agent has spoken on this job yet.
            </div>
          )}

          <div className="border-t border-[var(--border)] px-4 py-2 flex items-center justify-between">
            <div className="flex items-center gap-1.5">
              {(["conversation", "log"] as const).map((t) => (
                <button
                  key={t}
                  onClick={() => setTab(t)}
                  className={[
                    "px-2 py-1 rounded-md text-[11px] uppercase tracking-wide transition-colors",
                    tab === t
                      ? "bg-accent-soft text-accent"
                      : "text-[var(--text-dim)] hover:text-[var(--text)]",
                  ].join(" ")}
                >
                  {t}
                </button>
              ))}
              <span className="text-[11px] uppercase tracking-wide text-[var(--text-dim)] ml-1">
                {tab === "conversation" ? "what the team is saying" : "every message on the bus"}
              </span>
            </div>
            {tab === "conversation" ? (
              <>
                {data.conversation_truncated && (
                  <span className="mono">
                    the oldest {Math.max(0, (data.matched || 0) - (data.conversation_limit || 0))} message(s) are not shown
                  </span>
                )}
                {data.truncated && (
                  <span className="mono">older messages are outside the scanned window</span>
                )}
              </>
            ) : (
              <span className="mono">
                {(data.log || []).length} of {(data.matched || 0)} message(s)
              </span>
            )}
          </div>

          <ActivityFeed data={data} tab={tab} />
        </div>
      )}
    </div>
  );
}
