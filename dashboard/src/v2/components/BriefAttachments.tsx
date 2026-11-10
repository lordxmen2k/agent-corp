/**
 * A BRIEF THAT ACCEPTS FILES.
 *
 * The customer asked for it in their own words:
 *
 *   "also need a way for the brief to accept files so it can then work on
 *    them by reading the contents and figure out what to do"
 *
 * So a job can be opened with files attached, and the crew reads the
 * CONTENTS and works out what the job needs. That is the whole of it:
 * the files are not a thing the crew has to be told about, they are
 * the thing the crew READS.
 *
 * WHY THE CONTENTS TRAVEL IN THE BRIEF
 *
 * The brief is the one thing every crew member's path goes through: the
 * control plane sends it as the job's spec text, the CEO reads it, and
 * what the CEO decides is what the rest of the crew is told. So the
 * contents go there, quoted, where the CEO can read them and pass on
 * what matters.
 *
 * There is a second way -- the customer uploads the file to the job's
 * workspace and the crew reads it with its own read_file tool -- and it
 * is the better one: it carries a binary file, and it does not fill
 * the CEO's window. It needs an endpoint the control plane does not
 * have yet, and this file is written so that swapping the inlined
 * contents for an uploaded file is ONE function: `attachmentsSection`
 * is the only place that decides what the brief says about the files.
 *
 * THE ORDER MATTERS, AND IT IS DELIBERATE
 *
 * The kernel reads the deliverable contract out of the brief text, and
 * it reads the FIRST declaration it finds ("required files:",
 * "required sections", "deliverable contract:" -- see
 * `agentkernel/agentkernel/brief.py`). The customer's own words are
 * therefore first and the attachments are LAST, so a brief that says
 * what it wants says it FIRST and keeps saying it. A file that happens
 * to mention a contract does not override the brief that came with it.
 *
 * THE CAPS ARE THE KERNEL'S OWN NUMBERS
 *
 * The kernel attaches up to 40,000 characters of a deliverable into a
 * reviewer's window, and 24,000 of one file (tools.py). The same
 * numbers are used here, because the contents of an attachment are
 * exactly that kind of text, and a brief that silently loses the tail
 * of a file is a brief that lies.
 *
 * A file that is NOT text (a PDF, an image) travels as a file the
 * crew opens, not as text in the brief, and the brief says which it
 * is. A file that does not ARRIVE is never a reason to refuse the
 * job: it is named in the brief, the crew is told it did not arrive,
 * and the job page says so in the open. The crew is told what is
 * missing rather than left to guess, and the customer is never left
 * to guess either.
 */
import React, { useRef, useState } from "react";

/** The character budget for ONE file's contents: the kernel's own number. */
export const MAX_ATTACHMENT_CHARS = 24000;

/** The character budget for ALL the attachments in one brief. */
export const MAX_TOTAL_ATTACHMENT_CHARS = 40000;

/** The line that marks the start of the attachments section. */
export const ATTACHMENTS_MARKER = "=== ATTACHED FILES";

/**
 * The words that mark a file as one that did not arrive.
 *
 * The brief is the record: it is what the control plane keeps, and it
 * is what the job page reads back. So the phrase is a constant and
 * not a sentence somebody has to match by hand -- the job page opens
 * the attached-files panel by ITSELF when a file did not arrive,
 * because that is the one thing on the page the customer must not
 * have to go looking for.
 */
export const DID_NOT_ARRIVE_MARKER = "did not reach the product";

/**
 * The words that mark a file of which NOTHING reached the crew.
 *
 * Different from a file that did not arrive as a file but whose
 * contents were carried in the brief: that one the crew can work
 * from, and one it cannot is the one the customer has to hear about.
 */
export const NOTHING_CARRIED_MARKER = "could not be carried";

/** A file the customer attached to a job. */
export type Attachment = {
  name: string;
  size: number;
  /** The file's type, as the browser reported it. */
  kind: string;
  /** The contents, read as text. Empty when the file is not text. */
  text: string;
  /** Whether the contents could be read at all. */
  readable: boolean;
  /** How many characters the contents really have. */
  total: number;
  /** Whether the contents were cut to fit the budget. */
  truncated: boolean;
  /** The file's bytes, kept so they can be uploaded to the product. */
  bytes?: Uint8Array;
  /** The id the product gave the file, once it has taken it. */
  uploadedId?: string;
};

/**
 * Is this text really text?
 *
 * A NUL byte is what a binary file looks like once it has been read as
 * text, and a file with one in it is not something the crew can read.
 */
export function looksBinary(text: string): boolean {
  return text.indexOf("\u0000") >= 0;
}

/**
 * Cut the contents to what the budget allows, and say so when it cuts.
 *
 * The marker is written by the product, in the customer's file, so the
 * crew can see that there was more and that the product is the reason.
 */
export function clipText(text: string, max: number): { text: string; truncated: boolean } {
  if (text.length <= max) return { text, truncated: false };
  return {
    text:
      text.slice(0, max) +
      `\n\n[... the product read ${text.length} characters and showed the first ` +
      `${max}. The rest of this file was not carried into the brief. ...]`,
    truncated: true,
  };
}

/**
 * What one file says in the brief.
 *
 * The name is NOT in backticks on purpose: the kernel reads a
 * backticked name as a FILE THE DELIVERABLE MUST CONTAIN, and an
 * attached file is not a deliverable.
 */
export function attachmentBlock(a: Attachment): string {
  const head = `### ${a.name} — ${a.kind || "unknown type"}, ${a.size} bytes`;
  const notes: string[] = [];
  if (a.uploadedId) {
    notes.push(
      `The file itself is in this job's workspace as ${a.name}: read it with ` +
        `read_file, or look at it, if it is a picture.`,
    );
  } else if (a.readable) {
    notes.push(
      `The file itself ${DID_NOT_ARRIVE_MARKER}, so what is below is all ` +
        "there is of it.",
    );
  } else {
    notes.push(
      `The file ${DID_NOT_ARRIVE_MARKER}, and it is not text, so its ` +
        "contents could not be carried either. If the job needs what is " +
        "inside it, say so: the customer has to know it did not arrive.",
    );
  }
  if (!a.readable) return `${head}\n\n${notes.join("\n\n")}`;
  return `${head}\n\n${notes.join("\n\n")}\n\n${a.text}`;
}

/**
 * The section the brief carries.
 *
 * Empty when there is nothing attached -- a brief with no files must
 * not carry an empty section, or every brief would look like it had
 * attachments.
 */
export function attachmentsSection(attachments: Attachment[]): string {
  if (!attachments || attachments.length === 0) return "";
  const total = attachments.reduce((n, a) => n + a.text.length, 0);
  const lines: string[] = [];
  lines.push(`${ATTACHMENTS_MARKER} (${attachments.length}) ===`);
  lines.push("");
  lines.push(
    "The customer attached these files to this job. Their contents are " +
      "quoted below wherever they could be read: read them and work out " +
      "what the job actually needs. Where a file could not be read, it " +
      "says so -- that is a fact about the job, not a thing to skip.",
  );
  if (total > MAX_TOTAL_ATTACHMENT_CHARS) {
    lines.push("");
    lines.push(
      `[The product reads ${MAX_TOTAL_ATTACHMENT_CHARS} characters of attached ` +
        `files into a brief. These files come to ${total} characters, so what ` +
        `is below is what fitted.]`,
    );
  }
  for (const a of attachments) {
    lines.push("");
    lines.push(attachmentBlock(a));
  }
  lines.push("");
  lines.push("=== END ATTACHED FILES ===");
  return lines.join("\n");
}

/**
 * Split a brief back into the customer's words and the attachments.
 *
 * The job page shows the customer's brief and the attachments as two
 * things, because they are two things: what they asked for, and what
 * they gave to work from.
 */
export function splitBrief(brief: string): { brief: string; section: string } {
  const text = brief || "";
  const at = text.indexOf(ATTACHMENTS_MARKER);
  if (at < 0) return { brief: text.trim(), section: "" };
  return {
    brief: text.slice(0, at).trim(),
    section: text.slice(at).trim(),
  };
}

/**
 * Did a file in this section fail to arrive?
 *
 * The job page asks this so it can open the attached-files panel on
 * its own and say so in the open. A panel the customer has to click
 * to find a file that was LOST is a panel that hides the loss.
 */
export function sectionHasMissingFile(section: string): boolean {
  return (section || "").indexOf(DID_NOT_ARRIVE_MARKER) >= 0;
}

/**
 * What the job page says about the files that did not arrive.
 *
 * There are two facts here and they are not the same:
 *
 *   * a file that did not arrive as a FILE, but whose contents were
 *     carried in the brief -- the crew has what it needs;
 *   * a file that reached NOBODY -- the crew has nothing of it, and
 *     the customer has to know that, because the job may need it.
 *
 * So the page says WHICH of the two it is. "Something did not arrive"
 * is not good enough: the customer cannot act on it, and a customer
 * who cannot act on a warning stops reading warnings.
 *
 * Empty string when every file arrived.
 */
export function fileNotice(section: string): string {
  const s = section || "";
  if (s.indexOf(NOTHING_CARRIED_MARKER) >= 0) {
    return (
      "A file you attached did not reach the crew at all. It is named " +
      "below, and the brief tells the crew it did not arrive — if the " +
      "job needs what is inside it, say so."
    );
  }
  if (s.indexOf(DID_NOT_ARRIVE_MARKER) >= 0) {
    return (
      "Your file reached the crew as text in the brief below, but not " +
      "as a file. The crew is told which is which."
    );
  }
  return "";
}

/**
 * Read the files the customer chose.
 *
 * The browser does the reading (FileReader), so this is the one part
 * that cannot be tested in Node -- which is why everything it decides
 * is decided by the pure functions above.
 */
export async function readAttachments(files: File[]): Promise<Attachment[]> {
  const out: Attachment[] = [];
  for (const file of files) {
    let text = "";
    try {
      text = await readAsText(file);
    } catch {
      text = "";
    }
    const binary = looksBinary(text);
    const clipped = binary ? { text: "", truncated: false } : clipText(text, MAX_ATTACHMENT_CHARS);
    let bytes: Uint8Array | undefined;
    try {
      bytes = new Uint8Array(await file.arrayBuffer());
    } catch {
      bytes = undefined;
    }
    out.push({
      name: file.name,
      size: file.size,
      kind: file.type || "",
      text: clipped.text,
      readable: !binary,
      total: text.length,
      truncated: clipped.truncated,
      bytes,
    });
  }
  return out;
}

/** What the upload produced for the files the customer attached. */
export type PreparedAttachments = {
  /** The files that will travel with the job. */
  attachments: Attachment[];
  /** The files the product did not take, and why. */
  failed: { name: string; reason: string }[];
  /** The files of which NOTHING reaches the crew. */
  missing: string[];
};

/**
 * The files go up BEFORE the job is opened.
 *
 * A file the product cannot take must be found while the customer is
 * still here -- not after a job has been opened without it.
 *
 * A file whose CONTENTS travel in the brief anyway (a text file) is
 * not a reason to refuse: the crew can still work from what is in the
 * brief. And a file that is not text AND did not upload is not a
 * reason to refuse either: the customer's own words are a complete
 * job on their own, and a customer whose job was refused because of
 * a file has to do the work twice.
 *
 * What the product must not do is lose the file QUIETLY. So the
 * caller is told both things:
 *
 *   * `failed` -- the files the product did not take, and why, so the
 *     customer can be warned in the product's own words;
 *   * `missing` -- the files of which NOTHING reaches the crew: the
 *     ones that are not text, so their contents could not travel in
 *     the brief either.
 *
 * The job is opened either way. The brief names the file that did
 * not arrive, and the job page says it in the open.
 */
export async function prepareAttachments(
  attachments: Attachment[],
  upload: (a: Attachment) => Promise<{ id: string; name: string }>,
): Promise<PreparedAttachments> {
  const ready: Attachment[] = [];
  const failed: { name: string; reason: string }[] = [];
  const missing: string[] = [];
  for (const a of attachments) {
    try {
      const r = await upload(a);
      ready.push({ ...a, uploadedId: r.id });
    } catch (e: unknown) {
      failed.push({
        name: a.name,
        reason: e instanceof Error ? e.message : String(e),
      });
      // The file is STILL named in the brief, whatever happened to the
      // upload. A file that did not arrive must not be lost twice: if
      // it is not named, the crew is never told, the customer never
      // sees it on the job page, and the job quietly ignores the
      // picture the customer attached. Naming it is what makes the
      // brief able to say "this did not arrive".
      ready.push(a);
      if (!a.readable) {
        // Nothing of this one reaches the crew: it is not text, so
        // its contents could not travel in the brief either.
        missing.push(a.name);
      }
    }
  }
  return { attachments: ready, failed, missing };
}

/** FileReader, as a promise. */
function readAsText(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error || new Error("the file could not be read"));
    reader.readAsText(file);
  });
}

/**
 * The control the customer picks files with.
 *
 * It says what is attached, how big it is, and -- for a file that is
 * not text -- how it travels: as a file the crew opens, not as text
 * in the brief. A file the customer cannot see is worse than no file
 * at all, so what happens to it is on the screen, before the job is
 * opened.
 */
export function BriefAttachments({
  attachments,
  onChange,
}: {
  attachments: Attachment[];
  onChange: (next: Attachment[]) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const pick = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setBusy(true);
    setErr(null);
    try {
      const read = await readAttachments(Array.from(files));
      onChange([...attachments, ...read]);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  return (
    <div className="mb-4">
      <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">
        Attachments
      </div>
      <div className="flex items-center gap-3">
        <input
          ref={inputRef}
          type="file"
          multiple
          onChange={(e) => void pick(e.target.files)}
          aria-label="Attach files to this job"
          className="text-[11px] text-text-dim file:mr-3 file:rounded-md file:border-0 file:bg-bg-elev file:px-3 file:py-2 file:text-sm file:text-text"
        />
        {busy && <span className="text-[11px] text-text-dim">Reading the files…</span>}
      </div>

      {err && <div className="text-[11px] text-danger mt-1">{err}</div>}

      {attachments.length > 0 && (
        <ul className="mt-2 space-y-1">
          {attachments.map((a, i) => (
            <li
              key={`${a.name}-${i}`}
              className="flex items-center justify-between gap-2 text-[11px] text-text-dim"
            >
              <span className="truncate">
                {a.name}
                <span className="text-text-dim"> — {a.size} bytes</span>
                {!a.readable && (
                  <span className="text-amber">
                    {" "}
                    — not text: it goes to the crew as a file, not as text in
                    the brief
                  </span>
                )}
                {a.readable && a.truncated && (
                  <span className="text-amber">
                    {" "}
                    — only the first part is carried in the brief
                  </span>
                )}
              </span>
              <button
                onClick={() => onChange(attachments.filter((_, j) => j !== i))}
                className="text-text-dim hover:text-danger leading-none"
                title={`Remove ${a.name}`}
                aria-label={`Remove ${a.name}`}
              >
                ✕
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
