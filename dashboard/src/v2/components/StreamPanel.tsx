/** The live text: what an agent is writing, while it writes it.
 *
 * The work panel shows the crew and the conversation, but the answer
 * itself used to appear only when the whole response landed. This panel
 * shows the text as it is written, for the agent that is working on the
 * job right now.
 *
 * The text comes from the kernel's own live text channel, which the
 * control plane reads (``/threads/{id}/activity`` -> ``stream``). It is
 * NOT a new bus message kind: the existing message kinds keep meaning
 * exactly what they meant.
 */
import React from "react";
import { ActivityStream } from "../lib/api";

/**
 * The text of the stream, as it stands.
 *
 * Empty when there is no stream -- or nothing written yet.
 */
export function streamText(stream: ActivityStream | null | undefined): string {
  if (!stream) return "";
  return String(stream.text || "");
}

/** Whether the answer is still being written. */
export function isWriting(stream: ActivityStream | null | undefined): boolean {
  if (!stream) return false;
  return Boolean(stream.partial) && streamText(stream).length > 0;
}

export function StreamPanel({ stream }: { stream?: ActivityStream | null }) {
  const text = streamText(stream);
  if (!stream || !text.trim()) return null;
  const writing = isWriting(stream);
  return (
    <div className="border-t border-[var(--border)] px-4 py-3">
      <div className="flex items-center gap-2 mb-2 flex-wrap">
        <span className="text-[11px] uppercase tracking-wide text-[var(--text-dim)]">
          Writing
        </span>
        <span className="text-[12px] text-[var(--text)] font-medium">{stream.role}</span>
        {stream.model ? (
          <span className="mono text-[11px] text-[var(--text-dim)]">{stream.model}</span>
        ) : null}
        {writing ? <span className="pill pill-success">writing</span> : null}
      </div>
      <div className="text-[13px] leading-snug text-[var(--text)] whitespace-pre-wrap break-words">
        {text}
      </div>
    </div>
  );
}
