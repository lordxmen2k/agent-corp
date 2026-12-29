import React, { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, Bot, Thread, ThinkingMode } from "../lib/api";
import { DEFAULT_QUALITY_BAR, formatBar, qualityBarValue } from "../lib/score";
import {
  Attachment,
  BriefAttachments,
  attachmentsSection,
  fileNotice,
  prepareAttachments,
  sectionHasMissingFile,
  splitBrief,
} from "../components/BriefAttachments";
import { BotPortrait } from "../BotPortrait";
import { AutoWriteBrief } from "../components/AutoWriteBrief";
import {
  DeliverableSpec,
  briefWithContract,
  deliverableSpec,
  parseFileList,
  splitContract,
} from "../lib/contract";
import { WorkPanel } from "../components/WorkPanel";
import { ChangesPanel } from "../components/ChangesPanel";
import { ScorePanel } from "../components/ScorePanel";
import { ReviewPanel } from "../components/ReviewPanel";
import { AuthenticatedImage } from "../components/AuthenticatedImage";

/**
 * The QUALITY BAR: the score the work has to reach.
 *
 * v2.2.276. The customer asked for this, in their own words:
 *
 *   "the quality score of a job should default to 0.90 and be
 *    changeable by the user before the job is submitted. A (0.60 /
 *    1.00) for a finished job should only be acceptable if that is
 *    what is defined at the outset"
 *
 * So the bar is a PROMISE made at the outset. The customer sets it
 * when the job is opened -- in the Home page's submit box or in this
 * dialog -- it defaults to 0.90, and it can be changed BEFORE the job
 * is submitted, which is why it lives in the create forms and not on
 * the job page afterwards. The job page shows how the work did
 * against the promise.
 */

/**
 * The body the create call sends.
 *
 * The bar goes out WITH the job: it is only meaningful before the job
 * is submitted, and the control plane reads it once, when the job is
 * created.
 */
export function newThreadBody(fields: {
  title: string;
  brief: string;
  assigned_bots: string[];
  thinking_mode_override: ThinkingMode | "inherit_from_bot";
  quality_bar: string | number;
  attachments?: Attachment[];
  deliverable_files?: string;
}) {
  const title = fields.title.trim();
  const brief = fields.brief.trim();
  // A job with a title and no brief used to fall back to the title as
  // its brief -- that is still what happens.
  const words = brief || title;
  // v2.2.178. The files the customer attached travel in the brief, so
  // the crew READS their contents and works out what the job needs.
  const section = attachmentsSection(fields.attachments || []);
  // v2.2.178. The contract: the FILES this job must produce.
  //
  // The key is the kernel's ("required_files"), and the brief carries
  // the same contract in the kernel's own block so the crew reads it
  // too. Without it the job has no contract, and a job with no
  // contract can be shipped with nothing but its transcript in it.
  const spec = deliverableSpec(parseFileList(fields.deliverable_files || ""));
  // The contract goes on the brief BEFORE the attached files: the kernel
  // reads the FIRST contract declaration it finds, and the attached
  // files' contents are quoted below it.
  const withContract = briefWithContract(words, spec);
  const body: {
    title: string;
    brief: string;
    assigned_bots: string[];
    thinking_mode_override: ThinkingMode | "inherit_from_bot";
    quality_bar: number;
    deliverable_spec?: DeliverableSpec;
    deliverable_filename?: string;
  } = {
    title: title || brief.slice(0, 60),
    brief: section ? `${withContract}\n\n${section}` : withContract,
    assigned_bots: fields.assigned_bots,
    thinking_mode_override: fields.thinking_mode_override,
    quality_bar: qualityBarValue(fields.quality_bar),
  };
  if (spec) body.deliverable_spec = spec;
  if (spec) body.deliverable_filename = spec.entry;
  return body;
}

function timeAgo(t: number): string {
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export function humanState(thread: Thread, live: any | null): { label: string; tone: string; sub: string } {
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
  // v2.2.145: a PARKED job is waiting on the PROVIDER's plan window,
  // not on a person. The customer cannot act on it -- the kernel
  // resumes the job by itself when the provider's quota resets -- so
  // it must not borrow the "Waiting on you" state, which offers a
  // Release button and a question the customer was never asked.
  if (st === "parked") return { label: "Parked", tone: "text-amber", sub: "Waiting on the provider's plan window — it resumes by itself." };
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

/**
 * v2.2.390. `needsRelease` IS GONE.
 *
 * It answered "is this job waiting for the CUSTOMER to release it?", and
 * the button it guarded said "Approve & ship". Zero human in the loop
 * ever (v2.2.244): the CEO is the decider, so there is no release for a
 * person to give, and a job in `awaiting_user_approval` is a job the
 * kernel still owns.
 */

/**
 * THE ORDER OF THE JOB LIST: BY DATE AND TIME, NEWEST FIRST.
 *
 * v2.2.164. The list used to be ordered by `updated_at` -- the last time
 * a job was TOUCHED -- so a job that had just been created sank as soon
 * as an older job was worked on. The customer creates a job and looks
 * for it at the top of the list, and it was not there.
 *
 * Live proof on the deployed build: the newest job by creation sat at
 * position 3 of 232, because two older jobs had been updated after it.
 *
 * v2.2.166. The customer asked for the other end of the list too, so
 * there is a toggle. "newest" is by CREATION -- which is what "most
 * recent" means -- and "oldest" is the same rule read from the other
 * end.
 *
 * v2.2.177. The customer then asked for the PIN to come first:
 *
 *   "if a job is pinned then its fine for it to show first, ahead of
 *    anything else"
 *
 * and for a while that WAS the rule: PINNED FIRST, then NEWEST FIRST BY
 * CREATION.
 *
 * v2.2.332. THE CUSTOMER CHANGED THE RULE, AND SAID WHY.
 *
 *   "when it comes to the threads sorting the most recent jobs should
 *    always show on top so the 1h and 2h in order of date and time"
 *
 *   "its easier to sort them by date and time descending that would
 *    work also"
 *
 * The "1h and 2h" jobs were NOT at the top. Five jobs created THIRTY
 * DAYS EARLIER were, because they are pinned. The customer is looking
 * for the job they just created -- or the one running now -- and it is
 * buried under month-old pinned jobs.
 *
 * So the order is now BY DATE AND TIME, DESCENDING: the newest job is
 * first, and the PIN DOES NOT OUTRANK RECENCY. The pin survives as a
 * TIE-BREAK -- between two jobs created in the same second -- so it still
 * means something, but it cannot put a thirty-day-old job above a
 * one-hour-old one.
 *
 * The API orders the page the same way (`created_at DESC`) because the
 * PAGINATION is built on that order: if the two disagreed, page 1 would
 * hold one set of jobs and the list would render another.
 *
 * AND THE NUMBER THE LIST SHOWS IS THE NUMBER THE LIST IS SORTED BY.
 * The row used to print `timeAgo(updated_at)` while the order was built
 * on `created_at`, so the ages ran the WRONG WAY down the list -- the
 * pinned block read 31d, 31d, 31d, 31d, 27d while it was ordered by
 * creation. The row now prints the CREATION age, which is the field the
 * list is sorted by, and the tooltip carries the exact date and time.
 */
export type ThreadOrder = "newest" | "oldest";

/**
 * The order the job list is rendered in.
 *
 * v2.2.332: BY DATE AND TIME, NEWEST FIRST. The pin does not outrank
 * recency -- it breaks a tie between two jobs created in the same
 * second. The API orders the page the same way (`created_at
 * DESC|ASC`), because the PAGINATION is built on that order.
 */
export function orderThreads<T extends { pinned?: boolean; created_at: number; updated_at: number }>(
  list: T[],
  order: ThreadOrder = "newest",
): T[] {
  // v2.2.332. THE DATE AND TIME IS THE WHOLE ORDER. The pin and the
  // moving job are TIE-BREAKS: they decide between two jobs created in
  // the same second, and they decide it the same way in BOTH orders --
  // a tie-break is not a direction.
  //
  // v2.2.166 kept the creation comparison as the primary key; v2.2.177
  // put the PIN in front of it. The customer changed that on
  // 2026-11-22: the most recent job always shows on top, so the pin is
  // back to being a tie-break.
  const sign = order === "oldest" ? -1 : 1;
  return [...list].sort((a, b) => {
    if (b.created_at !== a.created_at) return sign * (b.created_at - a.created_at);
    const ap = a.pinned ? 1 : 0;
    const bp = b.pinned ? 1 : 0;
    if (ap !== bp) return bp - ap;
    // Two jobs created in the same second: the one touched last is the
    // one that is moving, so it goes first.
    return b.updated_at - a.updated_at;
  });
}

/** How many jobs the list shows before the operator asks for the rest. */
export const NEWEST_SHOWN = 3;

/**
 * The slice of an ALREADY ORDERED list the view renders. The order is
 * untouched -- the newest-first rule and its tests do not change.
 */
export function visibleThreads(ordered: Thread[], showAll: boolean): Thread[] {
  return showAll ? ordered : ordered.slice(0, NEWEST_SHOWN);
}

/**
 * The companies whose runtime is still serving. `null` means the list
 * could not be read, which is NOT the same as "no company exists": a
 * failed read must not make every legacy job claim its company is gone.
 *
 * A superseded company is a tombstone. Its row is still returned by
 * GET /api/companies, but boot recovery skips it and nothing serves its
 * files, so it counts as gone.
 */
export function liveCompanyIds(companies: any[] | null): string[] | null {
  if (companies === null) return null;
  return (companies || [])
    .filter((c) => c.status !== "superseded")
    .map((c) => c.id);
}

/**
 * Whether the company that ran a job can no longer serve its files.
 * The thread carries the company in assigned_bots as "legacy:<id>"; the
 * live view knows it too.
 */
export function companyIsMissing(
  thread: { assigned_bots: string[] },
  live: any | null,
  companyIds: string[] | null,
): boolean {
  if (companyIds === null) return false;
  const id =
    (live && live.legacy_company_id) ||
    (thread.assigned_bots.find((b) => b.startsWith("legacy:")) || "").replace(/^legacy:/, "");
  if (!id) return false;
  return !companyIds.includes(id);
}

/**
 * THE AGE THE LIST SHOWS IS THE AGE THE LIST IS SORTED BY. (v2.2.332)
 *
 * The row used to print the age of the job's LAST TOUCH, while the list
 * was ordered by its CREATION -- so the numbers down the list ran the
 * wrong way, and a customer reading the list could not tell which job
 * was the new one.
 *
 * The row now prints the CREATION age, and the tooltip carries the exact
 * date and time, because "1h ago" and "2h ago" do not say WHICH hour.
 */
export function jobMoment(created_at: number): string {
  const d = new Date(Number(created_at || 0) * 1000);
  if (Number.isNaN(d.getTime())) return "";
  return d.toISOString().slice(0, 16).replace("T", " ") + " UTC";
}

export function JobAge({ thread }: { thread: { created_at: number } }) {
  return (
    <span title={jobMoment(thread.created_at)}>{timeAgo(thread.created_at)}</span>
  );
}

/**
 * The star that marks a job as PINNED -- and takes the mark off again.
 *
 * v2.2.177. The customer asked for two things about the pin, and they
 * are the same thing seen from both ends: a PINNED job may sit ahead
 * of anything else, and a job must be able to come back DOWN. A pin
 * you cannot take off is a job that is stuck at the top of the list
 * forever, and the customer is the one who decides what the top of
 * the list is for.
 *
 * v2.2.332. THE PIN NO LONGER PUTS A JOB AT THE TOP OF THE LIST.
 *
 * The customer changed the order (the most recent job always shows on
 * top), so the pin no longer means "ahead of everything" -- it is a
 * TIE-BREAK between two jobs created in the same second.
 *
 * A control that lies about what it does is a defect: the tooltip used
 * to say "Pin to the top of the list", and after v2.2.332 that is not
 * what it does. So the tooltip says what it actually does.
 */
export function PinButton({
  pinned,
  onToggle,
}: {
  pinned: boolean;
  onToggle: () => void;
}) {
  return (
    <button
      onClick={(e) => {
        // The row is a button too: clicking the star must not open
        // the job as well.
        e.stopPropagation();
        onToggle();
      }}
      className="text-text-dim hover:text-amber leading-none"
      title={
        pinned
          ? "Unpin"
          : "Pin — among jobs created at the same time, this one goes first"
      }
      aria-label={pinned ? "Unpin job" : "Pin job"}
    >
      {pinned ? "★" : "☆"}
    </button>
  );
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
  // v2.2.166. EVERY job is listed, by default.
  //
  // The list used to be a page of twenty with the rest behind an
  // archive button, and the customer asked for all of them: a job you
  // created has to be FINDABLE, not one page away.
  const [order, setOrder] = useState<ThreadOrder>("newest");
  // The SEARCH. It is a SERVER search -- the rule lives in one place,
  // and it answers the same way however many jobs there are.
  const [searchText, setSearchText] = useState("");
  const [query, setQuery] = useState("");
  const [total, setTotal] = useState(0);
  // The list shows the newest three and says how many more there are.
  const [showAll, setShowAll] = useState(false);
  // The companies that still exist. A job whose company was deleted
  // keeps its marker, and every deliverable link for it would 404.
  // `null` means the list could not be read.
  const [companyIds, setCompanyIds] = useState<string[] | null>(null);

  // The search is debounced, so typing does not fire a request per
  // keystroke -- and the request that DOES fire carries what was typed
  // a moment ago, which is the point.
  React.useEffect(() => {
    const it = setTimeout(() => setQuery(searchText.trim()), 250);
    return () => clearTimeout(it);
  }, [searchText]);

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

  // Same trick for the order and the search: the 4 s poll is defined
  // once, so it would otherwise keep fetching with the values it had
  // on the first render.
  const orderRef = React.useRef<ThreadOrder>("newest");
  React.useEffect(() => {
    orderRef.current = order;
  }, [order]);
  const queryRef = React.useRef("");
  React.useEffect(() => {
    queryRef.current = query;
  }, [query]);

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
      const [t, b, c] = await Promise.all([
        // v2.2.166. EVERY job, in the order the customer asked for,
        // narrowed by the search if there is one. `limit: 0` is the
        // API's way of saying "everything".
        api.listThreads({
          limit: 0,
          offset: 0,
          order: orderRef.current,
          q: queryRef.current,
        }),
        api.listBots(),
        // A company that no longer exists must not fail the whole
        // refresh: the list still has to render.
        api.listCompanies().then((r) => r.companies).catch(() => null),
      ]);
      setThreads(t.threads);
      setTotal(t.total);
      setBots(b.bots);
      setCompanyIds(liveCompanyIds(c));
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

  // Changing the order or the search fetches immediately rather than
  // waiting for the next poll tick.
  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [order, query]);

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
    // v2.2.145: a PARKED job is waiting too -- on the provider's plan
    // window. The customer is not the one being waited on, but
    // hiding it from this tab would make it invisible: the job would
    // sit still and the dashboard would say nothing.
    else if (filter === "waiting") list = list.filter((t) => t.state === "awaiting_user" || t.state === "parked");
    else if (filter === "done") list = list.filter((t) => t.state === "done");
    // Pinned jobs first, then NEWEST FIRST BY CREATION.
    //
    // v2.2.164. The list used to be ordered by `updated_at` -- the last
    // time a job was TOUCHED -- so a job that had just been created
    // sank as soon as an older job was worked on. The customer creates a
    // job and looks for it at the top of the list, and it was not there.
    //
    // Live proof on the deployed build: the newest job by creation sat
    // at position 3 of 232, because two older jobs had been updated
    // after it.
    //
    // The API orders the page the same way (`pinned DESC, created_at
    // DESC`) because the PAGINATION is built on that order: sorting by
    // anything else here would render page 1 in one order and fetch it
    // in another.
    //
    // v2.2.166. The order holds on EVERY filter: the filter narrows
    // the list, and the order says which end of it the newest job is
    // at. And the customer asked for the other end too, so the order
    // is a toggle.
    return orderThreads(list, order);
  }, [threads, filter, order]);

  const shownThreads = visibleThreads(sortedThreads, showAll);

  // A deep link can point at a job older than the three the list shows.
  // The detail panel opens it, so the list must show its row too --
  // otherwise the operator sees a job with no row behind it. Only when
  // the selection changes: a refresh must not undo the operator's own
  // choice to collapse the list again.
  useEffect(() => {
    if (!selected || sortedThreads.length === 0) return;
    if (!sortedThreads.slice(0, NEWEST_SHOWN).some((t) => t.id === selected)) {
      setShowAll(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected]);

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
          <Link to="/new" className="text-xs px-3 py-1.5 rounded-md bg-accent text-bg hover:bg-accent/90 transition-colors">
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
        {/* v2.2.166. The SEARCH and the ORDER.
         *
         * The customer asked for two things here: to find a job without
         * scrolling for it, and to be able to look at the other end of
         * the list. The search is a server search (the rule lives in
         * one place), and the order is a toggle because "most recent"
         * is only one of the two orders a person might want.
         */}
        <div className="px-5 py-2 border-b border-[var(--border)] flex items-center gap-2">
          <input
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            placeholder="Search jobs..."
            aria-label="Search jobs"
            className="flex-1 px-2.5 py-1.5 rounded-md text-xs bg-[var(--bg)] border border-[var(--border)] text-text placeholder:text-text-muted focus:outline-none focus:border-[var(--accent)]"
          />
          <button
            onClick={() => setOrder((o) => (o === "newest" ? "oldest" : "newest"))}
            title={order === "newest" ? "Newest first — click for oldest first" : "Oldest first — click for newest first"}
            aria-label="Change the order of the job list"
            className="px-2 py-1.5 rounded-md text-xs whitespace-nowrap bg-[var(--bg)] border border-[var(--border)] text-text-muted hover:text-text transition-colors"
          >
            {order === "newest" ? "Newest first" : "Oldest first"}
          </button>
          {sortedThreads.length > NEWEST_SHOWN && (
            <button
              onClick={() => setShowAll((v) => !v)}
              aria-label="Show every job, or only the first three of the current order"
              className="px-2 py-1.5 rounded-md text-xs whitespace-nowrap bg-[var(--bg)] border border-[var(--border)] text-text-muted hover:text-text transition-colors"
            >
              {showAll
                ? `Show ${order === "newest" ? "newest" : "oldest"} ${NEWEST_SHOWN}`
                : `Show all ${sortedThreads.length}`}
            </button>
          )}
        </div>
        <div className="flex-1 overflow-y-auto">
          {shownThreads.length === 0 && (
            <div className="p-6 text-text-muted text-sm text-center">
              No threads here yet.
              <div className="mt-2">
                <Link to="/new" className="text-accent text-xs hover:underline">
                  Submit a brief →
                </Link>
              </div>
            </div>
          )}
          {shownThreads.map((t) => {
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
                    <JobAge thread={t} />
                    <PinButton pinned={!!t.pinned} onToggle={() => togglePin(t)} />
                  </div>
                </div>
              </div>
            );
          })}

          {/* v2.2.166. EVERY job is listed, so there is no archive and
              no page buttons. The count says what is on screen and what
              the search matched. */}
          <div className="px-5 py-3 flex items-center justify-between text-[11px] text-text-dim">
            <span>
              {total > 0
                ? query
                  ? `${sortedThreads.length} of ${total} jobs match "${query}"`
                  : shownThreads.length < sortedThreads.length
                    ? `Showing ${shownThreads.length} of ${sortedThreads.length} jobs`
                    : `${sortedThreads.length} job${sortedThreads.length === 1 ? "" : "s"}`
                : query
                  ? `No jobs match "${query}"`
                  : "No jobs yet"}
            </span>
            <span>
              {order === "newest" ? "Newest first" : "Oldest first"}
            </span>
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
            companyMissing={companyIsMissing(
              renderedThread,
              liveMap[renderedThread.id],
              companyIds,
            )}
          />
        )}
      </div>
    </div>
  );
}


export function NewThreadDialog({ bots, onClose, onCreated }: { bots: Bot[]; onClose: () => void; onCreated: (id: string) => void }) {
  const [title, setTitle] = useState("");
  const [brief, setBrief] = useState("");
  const [assigned, setAssigned] = useState<string[]>(bots.length ? [bots[0].id] : []);
  const [thinking, setThinking] = useState<ThinkingMode | "inherit_from_bot">("inherit_from_bot");
  // v2.2.276. The quality bar: the score the work has to reach. It
  // is held as a STRING because a half-typed number ("0.") must not
  // become NaN while the customer is still typing it.
  const [qualityBar, setQualityBar] = useState(formatBar(DEFAULT_QUALITY_BAR));
  // v2.2.178. The files the customer attached to the job.
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  // v2.2.178. The files this job must produce: the contract.
  const [deliverableFiles, setDeliverableFiles] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const create = async () => {
    if (!title.trim() && !brief.trim()) {
      setErr("Give it a title or a brief");
      return;
    }
    setBusy(true);
    try {
      // v2.2.178. The files go up BEFORE the job is opened, so a file
      // the product cannot take is found while the customer is here.
      //
      // A file that did not upload is NOT a reason to refuse the job.
      // The customer's words are a complete job on their own, and a
      // customer whose job is refused because of a file has to do the
      // work twice. The file is named in the brief, the crew is told
      // it did not arrive, and the job page says so in the open --
      // so nothing is lost quietly.
      const prepared = await prepareAttachments(attachments, (a) =>
        api.uploadAttachment({
          filename: a.name,
          contentType: a.kind,
          bytes: a.bytes || new Uint8Array(),
        }),
      );
      if (prepared.failed.length > 0) {
        // The job is NOT refused over a file the product could not
        // take. The customer is told here, and the job page says it
        // in the open too -- the record is the brief, so the fact
        // survives the reload and the crew reads it as well.
        setErr(
          `The product could not take ${prepared.failed
            .map((f) => f.name)
            .join(", ")}. The job was opened anyway — the crew will be told ` +
            `${prepared.failed.length > 1 ? "they" : "it"} did not arrive.`,
        );
      }
      const r = await api.openThread(
        newThreadBody({
          title,
          brief,
          assigned_bots: assigned,
          thinking_mode_override: thinking,
          quality_bar: qualityBar,
          attachments: prepared.attachments,
          deliverable_files: deliverableFiles,
        }),
      );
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
      <BriefAttachments attachments={attachments} onChange={setAttachments} />
      {/* v2.2.207. THE BRIEF, WRITTEN FROM THE FILES. The customer asked
          for "an auto-write feature, maybe as a toggle, that can write
          the brief from the actual files I send as attachments and self
          updates when more are added". */}
      <AutoWriteBrief
        attachments={attachments}
        instruction={brief}
        currentBrief={brief}
        onBrief={setBrief}
      />
      <label className="block text-xs uppercase tracking-widest text-text-muted mb-1">
        Quality bar
      </label>
      <div className="flex items-center gap-3 mb-1">
        <input
          type="number"
          min={0}
          max={1}
          step={0.05}
          value={qualityBar}
          onChange={(e) => setQualityBar(e.target.value)}
          aria-label="Quality bar"
          className="w-28 rounded-md px-3 py-2 text-sm focus:outline-none"
        />
        <span className="text-[11px] text-text-dim">
          — the score the work has to reach (0.00–1.00)
        </span>
      </div>
      <div className="text-[11px] text-text-dim mb-4">
        Defaults to 0.90. You can change it before the job is submitted; the
        finished job is judged against the bar you set here.
      </div>
      {/* v2.2.178. The contract: the FILES this job must produce.
          A document needs no contract; a landing page, an app or a game
          does, and without one the job can be shipped with nothing in
          it but its own transcript. */}
      <label className="block text-xs uppercase tracking-widest text-text-muted mb-1">
        Deliverable files
      </label>
      <input
        value={deliverableFiles}
        onChange={(e) => setDeliverableFiles(e.target.value)}
        placeholder="index.html, app.js, styles.css"
        aria-label="Deliverable files"
        className="w-full rounded-md px-3 py-2 text-sm focus:outline-none mb-1"
      />
      <div className="text-[11px] text-text-dim mb-4">
        Optional. Name the files the work has to produce, separated by
        commas — the job will not be delivered until they are all there.
        Leave it empty for a document.
      </div>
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


/**
 * The job page: one job, everything the customer needs to see about it.
 *
 * Exported so the page itself can be rendered and checked -- the
 * brief, the attached files, and the notice that says a file did not
 * reach the crew are the parts that must never be quietly wrong.
 */
export function ThreadDetail({ thread, bots, live, showAdvanced, setShowAdvanced, refresh, companyMissing }: {
  thread: Thread;
  bots: Bot[];
  live: any | null;
  showAdvanced: boolean;
  setShowAdvanced: (b: boolean) => void;
  refresh: () => Promise<void>;
  companyMissing?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [crewCount, setCrewCount] = useState(0);
  const [pinned, setPinned] = useState(!!thread.pinned);
  const [resuming, setResuming] = useState(false);

  const bot_ = bots.find((b) => thread.assigned_bots.includes(b.id));
  const hs = humanState(thread, live);
  // v2.2.178. The customer's own words, and the files they gave to
  // work from, are two things -- so they are split once, here.
  const briefParts = splitBrief(thread.brief || "");
  // v2.2.178. The contract is a third thing on the page: what the
  // customer asked for, what the work must produce, and what they gave
  // to work from.
  const contractParts = splitContract(briefParts.brief);

  // v2.2.390. THERE IS NO "APPROVE & SHIP" BUTTON.
  //
  // The customer ruled on this in v2.2.244 ("ZERO HUMAN IN THE LOOP
  // EVER") and the kernel obeyed -- it stopped parking jobs for a
  // person. The dashboard did not: it still offered a person a button
  // to decide, and the button was the last mile of a human in the
  // loop.
  //
  // Live proof, 2026-12-01: both of the operator's own Northwind Labs
  // rounds ended in "awaiting_user_approval" and both sat there until a
  // person carried them on by hand. The CEO is the decider, so there
  // is nothing for a person to decide and nothing for them to press.
  //
  // So the button is gone, and the endpoint it called is gone with it.

  // v2.2.210. A job that STOPPED can be carried on.
  //
  // The kernel gives up on a job when its fan-out barrier times out
  // three times in a row, and it used to be the end of the road: the
  // resume was refused, and the only advice the product gave was
  // "re-submit the brief" -- the customer paying twice for work the
  // company had already done.
  //
  // So a failed or abandoned job gets the same way out: a button that
  // says carry on, and keeps the brief, the contract, the files
  // already written and the reviewer's notes exactly where they are.
  const stopped =
    thread.state === "abandoned" ||
    (!!live && ["failed", "abandoned"].includes(String(live.state || "")));
  const showResume = stopped && !!live?.legacy_job_id;

  // The legacy company that ran this job. The thread carries it in
  // assigned_bots as "legacy:<company_id>"; the live view knows it too.
  const companyId =
    (live && (live as any).legacy_company_id) ||
    (thread.assigned_bots.find((b) => b.startsWith("legacy:")) || "").replace(
      /^legacy:/,
      "",
    );
  // v2.2.371. The NAME of the company doing the work. The live view
  // carries it; the thread's own marker carries only the id, and an id
  // is not a thing a person reads.
  const companyName = String(
    (live && (live as any).legacy_company_name) || "",
  );
  // The company that ran this job may have been deleted. Its files are
  // gone with it, so every deliverable link would 404.
  const companyGone = !!companyMissing && !!companyId;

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

  // The last mile. A job can be parked waiting for a human -- the
  // quality-budget gate escalated it, or an agent asked for a
  // decision. Releasing it used to mean calling the company
  // runtime's API by hand, which is exactly the kind of thing an
  // operator should never have to know. The control plane does it in
  // one call; this is the button.
  const carryOn = async () => {
    setResuming(true);
    setErr(null);
    try {
      await api.resumeThread(thread.id);
      await refresh();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setResuming(false);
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
          {/* v2.2.371. WHICH COMPANY IS DOING THIS JOB. The customer
              asked to know, and the answer belongs next to the job's
              own title -- not buried in a download URL. */}
          {(companyName || companyGone) && (
            <p className="text-xs text-text-muted mt-1.5">
              Company:{" "}
              <span className="text-text">{companyName || companyId}</span>
              {companyGone && (
                <span className="text-text-dim">
                  {" "}— this company was removed, so its files can no longer be downloaded
                </span>
              )}
            </p>
          )}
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
          <Link to={`/team`} className="text-xs text-text-dim hover:text-text-muted">
            View on Team →
          </Link>
        </div>
      )}

      {/* Brief. v2.2.178. When the job was opened with files, the brief
          carries their CONTENTS, and the customer's own words and the
          files are shown as the two things they are: what they asked
          for, and what they gave to work from. */}
      {thread.brief && (
        <div className="mt-5">
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">Brief</div>
          <div className="rounded-lg border border-[var(--border)] bg-bg-elev p-3 text-sm whitespace-pre-wrap">
            {contractParts.brief}
          </div>
          {contractParts.contract && (
            <div className="mt-2 rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2 text-xs whitespace-pre-wrap text-text-dim">
              <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1">
                Deliverable contract — the files the work must produce
              </div>
              {contractParts.contract}
            </div>
          )}
          {briefParts.section && (
            <>
              {/* v2.2.178. A file the product could not take is never
                  lost quietly: the job was opened anyway, the brief
                  names the file, and the fact is said HERE, in the
                  open, where the customer is already looking. */}
              {fileNotice(briefParts.section) && (
                <div className="mt-2 rounded-lg border border-amber/40 bg-amber/10 px-3 py-2 text-xs text-amber">
                  {fileNotice(briefParts.section)}
                </div>
              )}
              <details
                className="mt-2 rounded-lg border border-[var(--border)] bg-bg-elev"
                open={sectionHasMissingFile(briefParts.section)}
              >
                <summary className="cursor-pointer px-3 py-2 text-xs text-text-muted">
                  Attached files — the crew read these
                </summary>
                <div className="px-3 pb-3 text-xs whitespace-pre-wrap text-text-dim">
                  {briefParts.section}
                </div>
              </details>
            </>
          )}
        </div>
      )}

      {/* v2.1.3: Deliverables. When the worker has written a file
          even though the legacy orchestrator hasn't formally
          transitioned the task to DELIVERED (e.g. Sales yellow
          verdict, or CEO slow to call update_task), the file still
          goes here so the user can see it. Shown when state is
          "open" too — sometimes the work is done while the legacy
          task is still being audited. */}
      {!companyGone && live?.deliverables && live.deliverables.length > 0 && (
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
              <button
                type="button"
                onClick={() => {
                  void api
                    .downloadDeliverable(
                      companyId,
                      live.package.path,
                      live.package.name,
                    )
                    .catch((e: any) => setErr(String(e)));
                }}
                className="px-2 py-1 rounded text-[10px] font-mono bg-accent/20 text-accent hover:bg-accent/30 border border-accent/40"
                title={`Download every file as ${live.package.name}`}
              >
                Download all
              </button>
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
                    <button
                      type="button"
                      onClick={() => {
                        void api
                          .previewDeliverable(companyId, f.path)
                          .catch((e: any) => setErr(String(e)));
                      }}
                      className="text-[10px] text-accent hover:underline font-mono"
                      title="Open image in a new tab"
                    >
                      Preview
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      void api
                        .downloadDeliverable(companyId, f.path, f.name)
                        .catch((e: any) => setErr(String(e)));
                    }}
                    className="px-2 py-1 rounded text-[10px] font-mono bg-accent/20 text-accent hover:bg-accent/30 border border-accent/40"
                    title={`Download ${f.name}`}
                  >
                    Download
                  </button>
                </div>
                {/* For images, render an <img> preview alongside the text
                    content so they can see the rendered file before
                    downloading. The text fallback stays for non-images. */}
                {f.content_type && f.content_type.startsWith("image/") ? (
                  <div className="p-3 flex flex-col items-center gap-2">
                    <AuthenticatedImage
                      companyId={companyId}
                      filePath={f.path}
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

      {/* The quality score of the work: the product's own measure of
          it, with the criteria it was judged on. */}
      <ScorePanel threadId={thread.id} />

      {/* v2.2.205. THE REVIEWER'S VERDICTS.
          The customer asked: "do rejections come with explanations so
          they can be fixed?" So the verdict on each file is shown, with
          the reviewer's own notes -- the same notes the worker was
          given, read by the kernel's one reader. */}
      <ReviewPanel threadId={thread.id} />

      {/* v2.2.78: THE CHANGES AREA.
          A job that has shipped can still be changed. The customer
          asks here instead of opening a new job from scratch; the
          kernel produces the next version of the deliverable, and the
          version they already have stays downloadable. */}
      {!companyGone && (
        <ChangesPanel
          threadId={thread.id}
          taskId={live?.legacy_job_id || null}
          companyId={companyId}
        />
      )}

      {/* Actions */}
      <div className="mt-6 flex flex-wrap items-center gap-2">
        {showResume && (
          <button
            disabled={resuming}
            onClick={carryOn}
            className="px-4 py-2 rounded-md bg-accent text-bg font-medium text-sm hover:bg-accent/90 disabled:opacity-50"
            title="Carry on with this job — the brief, the files and the reviewer's notes all stay"
          >
            {resuming ? "Carrying on…" : "Carry on with this job"}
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