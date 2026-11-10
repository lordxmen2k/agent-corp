/**
 * THE DELIVERABLE CONTRACT: THE FILES THE WORK MUST PRODUCE.
 *
 * A document is one file. A landing page, a web app, a game and an image
 * set are SEVERAL files, and the checks that can judge them are not the
 * ones that judge a paragraph: "does it run" and "is every file there"
 * cannot be asked of a paragraph.
 *
 * So a job can carry a contract -- the files it must produce -- and the
 * kernel ENFORCES it: every named file must exist on disk, and the
 * entry point must load.
 *
 * WHY THE DASHBOARD HAS TO DO THIS
 *
 * The live proof is the Neuragreet job (2026-10-27). The contract went
 * out under the key "files". The kernel's ONE contract reader
 * (``agentkernel/agentkernel/brief.py``, ``contract_for``) copies a
 * structured spec's keys VERBATIM and then reads ``required_files`` --
 * so "files" was carried through, "required_files" was never set, and
 * the job had NO contract at all. With no contract, the auto-deliver
 * watchdog found one file in the job folder -- conversation.jsonl, the
 * TRANSCRIPT -- and shipped the job four seconds after the plan was
 * submitted, before the Programmer had written a line of code. The
 * customer received a zip of the transcript.
 *
 * So the key matters, and this module is the ONE place that knows it.
 *
 * THE BRIEF CARRIES IT TOO, IN THE FORM THE KERNEL PARSES
 *
 * The structured spec is the machine's copy. The brief's block is the
 * crew's copy, and the crew is what actually writes the files. The
 * block is the kernel's own format::
 *
 *     Deliverable contract:
 *       files: index.html, app.js, styles.css
 *       entry: index.html
 *       package: zip
 *
 * THE CUSTOMER'S WORDS COME FIRST
 *
 * The kernel reads the FIRST contract declaration it finds, so the
 * customer's own block wins over anything the product adds. The
 * product's block is appended LAST, and only when the customer asked
 * for it by naming files.
 */

/** The contract the kernel reads. The key names are the kernel's. */
export type DeliverableSpec = {
  /** The files the deliverable must contain. THE kernel reads this key. */
  required_files: string[];
  /** The file that must load: the one a reader opens. */
  entry?: string;
  /** Strings the entry point must contain. */
  contains?: string[];
  /** "zip" for a set of files. */
  package_format?: string;
};

/** The block header the kernel's parser looks for. */
export const DELIVERABLE_CONTRACT_MARKER = "Deliverable contract:";

/**
 * Is this a FILE NAME, or is it a sentence that happens to be there?
 *
 * The kernel's own rule (v2.2.146): a file name has no whitespace in
 * it and carries an extension. That is what separates ``styles.css``
 * from ``with no build step``.
 *
 * The same rule is used here, so the dashboard and the kernel agree
 * about what a file name is. A brief that needs a name with a space in
 * it cannot declare one -- and that is honest: the kernel could not
 * write it either.
 */
export function looksLikeFileName(item: string): boolean {
  const raw = String(item || "").trim();
  if (!raw) return false;
  if (/\s/.test(raw)) return false;
  const name = raw.split("/").pop() || "";
  if (!name.includes(".")) return false;
  const ext = name.split(".").pop() || "";
  if (!ext || ext.length > 12) return false;
  return true;
}

/**
 * Read a list of file names out of what the customer typed.
 *
 * Commas, spaces or newlines separate them: "index.html, app.js" and
 * "index.html app.js" are the same answer.
 */
export function parseFileList(text: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of String(text || "").split(/[,\s]+/)) {
    const item = raw.trim().replace(/^["'`]+|["'`]+$/g, "");
    if (!item || !looksLikeFileName(item)) continue;
    const key = item.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(item);
  }
  return out;
}

/**
 * The contract for a list of files, or nothing when there are none.
 *
 * A contract needs at least two files to be a contract: the kernel's
 * own reader treats a single file as a document, which is the old
 * behaviour and the right one.
 */
export function deliverableSpec(
  files: string[],
  entry?: string,
  contains?: string[],
): DeliverableSpec | null {
  const names = (files || []).map((f) => String(f || "").trim()).filter(Boolean);
  if (names.length < 2) return null;
  const spec: DeliverableSpec = { required_files: names };
  const wanted = String(entry || "").trim();
  spec.entry = names.includes(wanted) ? wanted : names[0];
  if (contains && contains.length) spec.contains = contains;
  spec.package_format = "zip";
  return spec;
}

/**
 * The contract as the brief states it, in the kernel's own format.
 *
 * Empty when there is no contract: a brief with no contract must not
 * carry an empty block, or every brief would look like it had one.
 */
export function contractBlock(spec: DeliverableSpec | null): string {
  if (!spec || !spec.required_files || spec.required_files.length < 2) return "";
  const lines: string[] = [];
  lines.push(DELIVERABLE_CONTRACT_MARKER);
  lines.push(`  files: ${spec.required_files.join(", ")}`);
  if (spec.entry) lines.push(`  entry: ${spec.entry}`);
  if (spec.contains && spec.contains.length) {
    lines.push(`  contains: ${spec.contains.join(", ")}`);
  }
  if (spec.package_format) lines.push(`  package: ${spec.package_format}`);
  return lines.join("\n");
}

/**
 * Split a brief into the customer's words and the product's contract.
 *
 * The job page shows the two as the two things they are: what they
 * asked for, and what the work has to produce.
 */
export function splitContract(brief: string): { brief: string; contract: string } {
  const text = brief || "";
  const at = text.indexOf(DELIVERABLE_CONTRACT_MARKER);
  if (at < 0) return { brief: text.trim(), contract: "" };
  return {
    brief: text.slice(0, at).trim(),
    contract: text.slice(at).trim(),
  };
}

/**
 * The brief, with the contract on the end of it.
 *
 * The customer's words come FIRST and the contract LAST, because the
 * kernel reads the FIRST contract declaration it finds -- and what the
 * customer asked for beats what the product inferred.
 */
export function briefWithContract(brief: string, spec: DeliverableSpec | null): string {
  const block = contractBlock(spec);
  if (!block) return (brief || "").trim();
  return `${(brief || "").trim()}\n\n${block}`;
}
