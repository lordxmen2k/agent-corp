/**
 * THE CHANGES AREA of a job.
 *
 * A job that has shipped can still be changed. The customer asks here
 * instead of opening a new job from scratch; the kernel produces the
 * next version of the deliverable, and the version they already have
 * stays downloadable. A QUESTION is the other kind of request: the CEO
 * answers it and the deliverable is left alone.
 *
 * The kernel decides what happens -- this panel only shows what the
 * kernel decided. In particular a REFUSAL is shown as a refusal (the
 * job is still running, there is nothing to change, the request was
 * empty) instead of looking like a silent failure.
 */
import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  ApiError,
  ChangeRequest,
  DeliverableVersion,
  versionFilePath,
} from "../lib/api";

/** How often the panel re-reads the kernel's answer. */
const POLL_MS = 5000;

/** What a request's status reads like, and how it is coloured. */
const STATUS: Record<string, { label: string; cls: string }> = {
  open: { label: "received", cls: "pill" },
  working: { label: "working", cls: "pill pill-cyan" },
  done: { label: "done", cls: "pill pill-success" },
  declined: { label: "declined", cls: "pill pill-danger" },
};

/**
 * What a failed download or preview says.
 *
 * The status travels with the message: a 404 means the file is not
 * there any more, a 401 means the key is missing. "Something went
 * wrong" is not an answer an operator can act on.
 */
function fileProblem(e: unknown): string {
  if (e instanceof ApiError) return e.message; // "404 Not Found: the file is gone"
  return e instanceof Error ? e.message : String(e);
}

export function ChangesPanel({
  threadId,
  taskId,
  companyId,
}: {
  threadId: string;
  /** The kernel's job id -- the folder the versions live in. */
  taskId: string | null;
  /** The legacy company that ran the job (the deliverable endpoint). */
  companyId: string;
}) {
  const [changes, setChanges] = useState<ChangeRequest[]>([]);
  const [versions, setVersions] = useState<DeliverableVersion[]>([]);
  const [note, setNote] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [sending, setSending] = useState<"change" | "question" | null>(null);
  const [problem, setProblem] = useState<{ status: number | null; message: string } | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);
  const alive = useRef(true);

  const load = useCallback(async () => {
    try {
      const r = await api.threadChanges(threadId);
      if (!alive.current) return;
      setChanges(r.changes || []);
      setVersions(r.versions || []);
      setNote(r.note || null);
      setJobId(r.task_id || null);
      setLoadError(null);
    } catch (e: unknown) {
      if (!alive.current) return;
      setLoadError(e instanceof Error ? e.message : String(e));
    }
  }, [threadId]);

  // The kernel keeps working after the request is sent (a revision is
  // produced, the CEO answers a question), so the panel keeps reading
  // the kernel's answer instead of showing what was true when the
  // page was opened.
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

  // The version the customer has now. The kernel marks it `live`.
  const current =
    versions.find((v) => v.live) ||
    versions.slice().sort((a, b) => b.version - a.version)[0] ||
    null;

  // The job the versions belong to. The live view knows it; the
  // changes endpoint knows it too.
  const job = taskId || jobId;

  /**
   * Send the request. `kind` is what the customer chose: a change
   * produces the next version, a question is answered.
   */
  const send = async (kind: "change" | "question") => {
    setSending(kind);
    setProblem(null);
    setSent(null);
    try {
      const r = await api.createThreadChange(threadId, { text: text.trim(), kind });
      setText("");
      setSent(
        r.action
          ? `Sent. The kernel: ${r.action}.`
          : kind === "question"
            ? "Sent. The CEO has the question."
            : `Sent. Version ${r.version} is on its way.`
      );
      await load();
    } catch (e: unknown) {
      // A refusal is an answer. Show what the kernel said, with the
      // status code, so "the job is still running" never looks like
      // a button that did nothing.
      if (e instanceof ApiError) {
        setProblem({ status: e.status, message: e.detail || e.message });
      } else {
        setProblem({
          status: null,
          message: e instanceof Error ? e.message : String(e),
        });
      }
    } finally {
      setSending(null);
    }
  };

  /**
   * Open or download a file of a version.
   *
   * The bytes are fetched WITH the API key (the helpers do that), so
   * a protected API still gives the customer their file. A failure is
   * shown with the server's own words -- an error the operator cannot
   * see is worse than a crash.
   */
  const openFile = (run: () => Promise<void>) => {
    setFileError(null);
    void run().catch((e: unknown) => setFileError(fileProblem(e)));
  };

  const ordered = versions.slice().reverse();
  const noJob = !!note;

  return (
    <div className="mt-6">
      <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">
        Changes
        {current && (
          <span className="ml-2 normal-case tracking-normal text-text-dim">
            — current version v{current.version}
            {current.files.length > 0
              ? ` · ${current.files.length} file${current.files.length === 1 ? "" : "s"}`
              : ""}
          </span>
        )}
      </div>

      {loadError && (
        <div className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 mb-3">
          <div className="text-[11px] uppercase tracking-widest text-danger">
            Could not read the changes area
          </div>
          <div className="text-[12px] text-danger mt-0.5 break-words">{loadError}</div>
        </div>
      )}

      {/* Every version of the deliverable. The current one, and the
          ones the customer already has. The old ones stay
          downloadable -- a change must never cost the customer what
          they already got. */}
      {ordered.length > 0 && (
        <div className="mb-3 space-y-2">
          {ordered.map((v) => {
            const isCurrent = !!current && current.version === v.version;
            return (
              <div
                key={v.version}
                className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2"
              >
                <div className="flex items-center gap-2 mb-1 flex-wrap">
                  <span className="font-mono text-xs text-text">v{v.version}</span>
                  <span className={`pill ${isCurrent ? "pill-success" : ""}`}>
                    {isCurrent ? "current" : "superseded"}
                  </span>
                  <span className="text-[11px] text-text-dim">
                    {v.files.length} file{v.files.length === 1 ? "" : "s"}
                  </span>
                </div>
                {v.files.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {v.files.map((f) => {
                      const name = f.path.split("/").pop() || f.path;
                      // v2.2.88: the CONTRACT carries the path the
                      // deliverable endpoint serves. The dashboard must
                      // not have to know the on-disk layout -- a layout
                      // is not a contract, and it changes.
                      const served =
                        f.workspace_path ||
                        (job ? versionFilePath(job, v, f.path) : null);
                      if (!served || !companyId) {
                        return (
                          <span
                            key={f.path}
                            className="px-2 py-1 rounded text-[10px] font-mono bg-card text-text-dim border border-[var(--border)]"
                            title={f.path}
                          >
                            {name}
                          </span>
                        );
                      }
                      return (
                        <span key={f.path} className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() =>
                              openFile(() => api.previewDeliverable(companyId, served))
                            }
                            className="px-2 py-1 rounded text-[10px] font-mono bg-card text-text-muted hover:text-text border border-[var(--border)]"
                            title={`Preview ${f.path} in a new tab`}
                          >
                            preview
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              openFile(() =>
                                api.downloadDeliverable(companyId, served, name),
                              )
                            }
                            className="px-2 py-1 rounded text-[10px] font-mono bg-accent/20 text-accent hover:bg-accent/30 border border-accent/40"
                            title={`Download ${f.path} (${f.bytes} bytes)`}
                          >
                            {name}
                          </button>
                        </span>
                      );
                    })}
                  </div>
                ) : (
                  <div className="text-[11px] text-text-dim">
                    No files in this version.
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* A file that would not open or download. Shown with the
          server's own words -- the operator has to know whether the
          file is gone or the key is missing. */}
      {fileError && (
        <div className="mb-3 rounded-lg border border-danger/40 bg-danger/10 px-3 py-2">
          <div className="text-[10px] uppercase tracking-widest text-danger">
            The file would not open
          </div>
          <div className="text-[12px] text-danger mt-0.5 whitespace-pre-wrap break-words">
            {fileError}
          </div>
        </div>
      )}

      {/* What the customer asked for. */}
      {changes.length > 0 && (
        <div className="mb-3 space-y-2">
          {changes.map((c) => {
            const status = STATUS[c.status] || { label: c.status, cls: "pill" };
            return (
              <div
                key={c.id}
                className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2"
              >
                <div className="flex items-center gap-2 mb-1 flex-wrap">
                  <span className="text-[10px] uppercase tracking-wider text-text-muted">
                    {c.kind === "question" ? "Question" : "Change"}
                  </span>
                  <span className={`pill ${status.cls}`}>{status.label}</span>
                  {c.kind === "change" && c.version > 0 && (
                    <span className="text-[10px] text-text-dim font-mono">· v{c.version}</span>
                  )}
                </div>
                <div className="text-sm text-text whitespace-pre-wrap break-words">
                  {c.text}
                </div>
                {c.answer && (
                  <div className="mt-2 pl-2 border-l-2 border-accent/40 text-sm text-text-muted whitespace-pre-wrap break-words">
                    {c.answer}
                  </div>
                )}
                {c.notes && (
                  <div className="mt-1 text-[11px] text-text-dim">{c.notes}</div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* The empty state. A job nobody has changed is not a broken
          panel -- it is a job that was delivered as it is. */}
      {changes.length === 0 && !noJob && !loadError && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2 mb-3">
          <div className="text-sm text-text-muted">No change requests yet</div>
          <div className="text-[11px] text-text-dim mt-1">
            {current
              ? `This job was delivered as v${current.version} and has not been changed since.`
              : "This job has not been changed since it was delivered."}
          </div>
        </div>
      )}

      {noJob && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2 mb-3">
          <div className="text-sm text-text-muted">Nothing to change yet</div>
          <div className="text-[11px] text-text-dim mt-1">
            This job has not been dispatched yet, so there is no delivered work
            to change or ask about.
          </div>
        </div>
      )}

      {/* The ask. Two actions, two kinds: a change produces the next
          version, a question is answered and leaves the deliverable
          alone. */}
      {!noJob && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev p-3">
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={3}
            placeholder="Describe what you want changed — or ask a question about this job…"
            className="w-full rounded bg-bg border border-[var(--border)] px-2 py-1.5 text-sm font-mono resize-y"
          />
          <div className="mt-2 flex items-center gap-2 flex-wrap">
            <button
              disabled={sending !== null}
              onClick={() => send("change")}
              className="px-3 py-1 rounded text-[11px] font-medium bg-accent text-bg hover:bg-accent/90 disabled:opacity-50"
              title="A change re-opens the job and produces the next version. The version you already have stays downloadable."
            >
              {sending === "change" ? "Sending…" : "Request a change"}
            </button>
            <button
              disabled={sending !== null}
              onClick={() => send("question")}
              className="px-3 py-1 rounded text-[11px] font-medium border border-[var(--border)] text-text-muted hover:text-text disabled:opacity-50"
              title="A question goes to the CEO and is answered. The deliverable is left alone."
            >
              {sending === "question" ? "Sending…" : "Ask a question"}
            </button>
          </div>
          <div className="text-[11px] text-text-dim mt-1.5">
            The kernel decides what happens with the request.
          </div>
        </div>
      )}

      {/* The kernel's refusal, in the kernel's words. */}
      {problem && (
        <div className="mt-2 rounded-lg border border-danger/40 bg-danger/10 px-3 py-2">
          <div className="text-[10px] uppercase tracking-widest text-danger">
            {problem.status ? `Refused (${problem.status})` : "Could not send the request"}
          </div>
          <div className="text-[12px] text-danger mt-0.5 whitespace-pre-wrap break-words">
            {problem.message}
          </div>
        </div>
      )}

      {sent && (
        <div className="mt-2 rounded-lg border border-accent/40 bg-accent/10 px-3 py-2 text-[12px] text-accent">
          {sent}
        </div>
      )}
    </div>
  );
}
