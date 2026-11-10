/**
 * THE REVIEWER'S VERDICTS, AND WHAT HAS TO CHANGE.
 *
 * The customer asked:
 *
 *   "do rejections come with explanations so they can be fixed?"
 *
 * The answer has to be ON THE JOB, where the rejection happened, and it
 * has to be the reviewer's OWN words -- a paraphrase is not an
 * explanation the customer can act on, and a file marked "rejected"
 * with no reason is a dead end.
 *
 * So this panel shows, for every file the crew produced:
 *
 *   * the verdict -- passed, rejected, under review, being written;
 *   * the notes the reviewer left, verbatim;
 *   * when a file was rejected WITHOUT notes, that fact in as many
 *     words. A missing explanation is not an explanation.
 *
 * The notes come from the kernel's one reader, so what the customer
 * reads here is what the worker was told to fix. That is the point of
 * the panel: the customer and the crew are looking at the same notes.
 *
 * The panel keeps reading while the job is open, because a rejection
 * happens WHILE a job runs and a single read on mount would show a
 * job that has not been reviewed yet.
 */
import React, { useCallback, useEffect, useRef, useState } from "react";
import { api, ThreadReviews } from "../lib/api";

/** How often the panel re-reads the reviews. */
const POLL_MS = 6000;

/** How much of the notes is shown before it is folded away. */
const NOTES_PREVIEW = 700;

/** The colour a verdict is drawn in. */
const VERDICT_CLASS: Record<string, string> = {
  passed: "pill-success",
  rejected: "pill-danger",
  "under review": "pill-amber",
  "being written": "pill-violet",
  // v2.2.229. OWED -- a declared file no piece of the job owns. It is
  // the file the customer is still waiting for, so it is shown, not
  // hidden behind the pieces that ARE being worked on.
  owed: "pill-amber",
  replaced: "",
  unknown: "",
};

/**
 * The reviewer's notes.
 *
 * Long notes are folded, because a note of three thousand characters
 * with nothing else on the screen is a wall, not an explanation. The
 * whole note is always there -- the toggle only decides how much is
 * drawn at once.
 */
function ReviewerNotes({ notes }: { notes: string }) {
  const [open, setOpen] = useState(false);
  if (!notes) return null;
  const long = notes.length > NOTES_PREVIEW;
  const shown = open || !long ? notes : notes.slice(0, NOTES_PREVIEW).trimEnd();
  return (
    <div className="mt-1.5">
      <div className="text-[11px] text-text-muted mb-1">The reviewer said:</div>
      <div className="rounded-md border border-[var(--border)] bg-bg px-2.5 py-2 text-[12px] text-text whitespace-pre-wrap break-words">
        {shown}
        {long && !open && "…"}
      </div>
      {long && (
        <button
          type="button"
          className="mt-1 text-[11px] text-text-muted underline"
          onClick={() => setOpen((v) => !v)}
        >
          {open ? "Show less" : `Show the rest (${notes.length - NOTES_PREVIEW} more characters)`}
        </button>
      )}
    </div>
  );
}

/** One file: its verdict, and the notes that explain it. */
export function ReviewedFile({ file }: { file: ThreadReviews["files"][number] }) {
  return (
    <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2.5">
      <div className="flex items-center gap-2 flex-wrap">
        <span className={`pill ${VERDICT_CLASS[file.verdict] || ""}`}>
          {file.verdict}
        </span>
        <span className="font-mono text-[13px] text-text break-all">
          {file.file}
        </span>
        {file.revisions > 0 && (
          <span className="text-[11px] text-text-dim">
            sent back {file.revisions} {file.revisions === 1 ? "time" : "times"}
          </span>
        )}
        {file.role && <span className="text-[11px] text-text-dim">{file.role}</span>}
      </div>

      {file.verdict === "rejected" && !file.has_notes && (
        <div className="text-[11px] text-text-dim mt-1.5">
          The reviewer rejected this file without leaving notes, so there is
          nothing to act on here yet.
        </div>
      )}

      <ReviewerNotes notes={file.notes} />
    </div>
  );
}

/**
 * The whole panel.
 *
 * A job nobody has reviewed yet says so. A job whose files were all
 * accepted says that too. Only the files are listed when there is
 * something to say about them.
 */
export function ReviewPanel({ threadId }: { threadId: string }) {
  const [reviews, setReviews] = useState<ThreadReviews | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const alive = useRef(true);

  const load = useCallback(async () => {
    try {
      const r = await api.threadReviews(threadId);
      if (!alive.current) return;
      setReviews(r);
      setError(null);
    } catch (e: unknown) {
      if (!alive.current) return;
      setReviews(null);
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [threadId]);

  useEffect(() => {
    alive.current = true;
    let timer: number | undefined;
    const tick = async () => {
      await load();
      if (!alive.current) return;
      timer = window.setTimeout(tick, POLL_MS);
    };
    tick();
    return () => {
      alive.current = false;
      if (timer) window.clearTimeout(timer);
    };
  }, [load]);

  const files = reviews?.files || [];
  const rejected = files.filter((f) => f.verdict === "rejected");
  const owed = files.filter((f) => f.verdict === "owed");

  return (
    <div className="mt-5">
      <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">
        The reviewer&apos;s verdict
      </div>

      {loading && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2 text-sm text-text-dim">
          Reading the reviewer&apos;s verdicts…
        </div>
      )}

      {!loading && error && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2">
          <div className="text-sm text-text-muted">
            The reviewer&apos;s verdicts could not be read.
          </div>
          <div className="text-[11px] text-text-dim mt-1 break-words">{error}</div>
        </div>
      )}

      {!loading && !error && files.length === 0 && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2">
          <div className="text-sm text-text-muted">
            {reviews?.note || "The reviewer has not ruled on any file of this job yet."}
          </div>
        </div>
      )}

      {!loading && !error && files.length > 0 && (
        <div className="space-y-2">
          <div className="text-[11px] text-text-muted">
            {rejected.length === 0 && owed.length === 0
              ? `The reviewer accepted ${files.length} ${files.length === 1 ? "file" : "files"}.`
              : `The reviewer rejected ${rejected.length} of ${files.length} ${
                  files.length === 1 ? "file" : "files"
                }. The notes are below, so you can see what has to change.${
                  owed.length
                    ? ` ${owed.length} ${
                        owed.length === 1 ? "file is" : "files are"
                      } still owed -- the job declared ${
                        owed.length === 1 ? "it" : "them"
                      } and nobody is working on ${
                        owed.length === 1 ? "it" : "them"
                      } yet.`
                    : ""
                }`}
          </div>
          {files.map((f) => (
            <ReviewedFile key={f.file} file={f} />
          ))}
        </div>
      )}
    </div>
  );
}
