/**
 * THE BRIEF, WRITTEN FROM THE CUSTOMER'S OWN FILES.
 *
 * The customer asked for it:
 *
 *   "we need an auto-write feature, maybe as a toggle, that can write
 *    the brief from the actual files I send as attachments and self
 *    updates when more are added like if I upload information on what a
 *    project is and its implementation its able to guide the brief in
 *    that direction based on what is being asked to be built"
 *
 * So: a TOGGLE, and the brief written from the files.
 *
 *   * the toggle is the customer's choice -- some people want to write
 *     the brief themselves, and a feature that takes the words away
 *     from them is a feature they have to fight;
 *   * with it on, the brief is written FROM THE FILES: the documents
 *     the customer attached are what the crew is told the job is;
 *   * and it SELF-UPDATES: when more files are added, the brief is
 *     written again, from the new files and the brief that is already
 *     there, so the new information steers it -- which is what the
 *     customer asked for ("guide the brief in that direction").
 *
 * The files travel as BYTES, not as text: a PDF is not text, and the
 * product (not the browser) is where a PDF is read. The bytes go up
 * and the brief comes back.
 */
import React, { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { Attachment } from "./BriefAttachments";

/**
 * The bytes of a file, as base64.
 *
 * In chunks: a PDF of a few hundred kilobytes is a long string for
 * `String.fromCharCode` to be handed at once, and the browser refuses
 * the call rather than the customer's file.
 */
export function bytesToBase64(bytes: Uint8Array | undefined): string {
  if (!bytes || bytes.length === 0) return "";
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(
      null,
      Array.from(bytes.subarray(i, i + chunk)) as unknown as number[],
    );
  }
  return btoa(binary);
}

/**
 * The files the writer is given.
 *
 * The bytes AND the text: a file the browser could read is sent as
 * text (which is exact), and the bytes are sent too, so the product can
 * read a file the browser could not.
 */
export function sourcesForAutoWrite(
  attachments: Attachment[],
): { name: string; text: string; content_base64: string }[] {
  return (attachments || []).map((a) => ({
    name: a.name,
    text: a.readable ? a.text : "",
    content_base64: bytesToBase64(a.bytes),
  }));
}

/** What the writer is told about the job it is writing the brief for. */
export type AutoWriteBody = {
  instruction: string;
  current_brief: string;
  sources: { name: string; text: string; content_base64: string }[];
};

export function AutoWriteBrief({
  attachments,
  instruction,
  currentBrief,
  onBrief,
  label = "Write the brief from my files",
}: {
  attachments: Attachment[];
  instruction: string;
  currentBrief: string;
  onBrief: (brief: string) => void;
  label?: string;
}) {
  const [enabled, setEnabled] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const written = useRef<number>(-1);
  const running = useRef(false);

  const write = async () => {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setErr(null);
    try {
      const body: AutoWriteBody = {
        instruction,
        current_brief: currentBrief,
        sources: sourcesForAutoWrite(attachments),
      };
      const r = await api.autoWriteBrief(body);
      if (r && r.error) {
        setErr(r.error);
        return;
      }
      if (!r || !r.brief) {
        setErr("the brief came back empty");
        return;
      }
      onBrief(r.brief);
      const files = (r.sources || []).length;
      setNote(
        files
          ? `Written from ${files} file${files === 1 ? "" : "s"}.`
          : "Written from your message.",
      );
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      running.current = false;
      setBusy(false);
    }
  };

  // SELF UPDATE. When the toggle is on and a file has been added, the
  // brief is written again -- from the new files AND the brief that is
  // already there, so the new information steers it.
  useEffect(() => {
    if (!enabled) return;
    const count = attachments.length;
    if (count === 0) return;
    if (written.current === count) return;
    written.current = count;
    void write();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, attachments.length]);

  return (
    <div className="mb-3">
      <label className="flex items-center gap-2 text-xs text-text-muted cursor-pointer">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(e) => {
            setEnabled(e.target.checked);
            if (!e.target.checked) {
              written.current = -1;
              setNote(null);
            }
          }}
          className="accent-[var(--accent)]"
        />
        {label}
      </label>
      {enabled && (
        <div className="mt-2 flex items-center gap-3">
          <button
            onClick={() => void write()}
            disabled={busy}
            className="px-3 py-1.5 rounded-md border border-[var(--border)] text-xs text-text-muted hover:text-text disabled:opacity-60"
          >
            {busy ? "Writing the brief…" : "Write the brief now"}
          </button>
          {note && <span className="text-[11px] text-text-dim">{note}</span>}
        </div>
      )}
      {err && <div className="text-[11px] text-danger mt-1">{err}</div>}
    </div>
  );
}
