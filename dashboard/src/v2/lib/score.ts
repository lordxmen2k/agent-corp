/**
 * How the quality score of a job is presented.
 *
 * The score is the product's own measure of the work, so it is shown
 * as it is: a low score is a low score, and a job nobody has scored
 * yet is NOT a job with a score of zero. The two are different facts
 * and the UI has to keep them apart.
 *
 * And the score is judged against the BAR the customer set when the
 * job was opened -- not against an abstract 1.00. The customer's own
 * words:
 *
 *   "the quality score of a job should default to 0.90 and be
 *    changeable by the user before the job is submitted. A (0.60 /
 *    1.00) for a finished job should only be acceptable if that is
 *    what is defined at the outset"
 *
 * So a job whose bar is 0.90 reads "0.60 / 0.90", and the panel says
 * in one plain sentence whether the work met it.
 *
 * This file holds the arithmetic and the wording rules only -- no
 * React -- so the rules can be tested on their own.
 */
import type { ThreadScore } from "./api";

export type ScoreTone = "good" | "fair" | "poor";

/**
 * The bar a job gets when the customer sets none.
 *
 * The product's default, and the number the control plane falls back
 * to when a thread carries no bar of its own.
 */
export const DEFAULT_QUALITY_BAR = 0.9;

/** The score as a fraction of the maximum, clamped to 0..1. */
export function scoreRatio(score: number, max: number): number {
  if (!Number.isFinite(score) || !Number.isFinite(max) || max <= 0) return 0;
  return Math.max(0, Math.min(1, score / max));
}

/**
 * The band the score falls in. The band LABEL is the server's word
 * ("strong", "weak", whatever the kernel says); this is only the
 * colour it is drawn in.
 */
export function scoreTone(ratio: number): ScoreTone {
  if (ratio >= 0.75) return "good";
  if (ratio >= 0.5) return "fair";
  return "poor";
}

/** The score as the customer reads it: "0.82 / 1.00". */
export function formatScore(score: number, max: number): string {
  const s = Number.isFinite(score) ? score.toFixed(2) : "—";
  const m = Number.isFinite(max) ? max.toFixed(2) : "—";
  return `${s} / ${m}`;
}

/** The bar on its own: "0.90". */
export function formatBar(bar: number): string {
  return Number.isFinite(bar) ? bar.toFixed(2) : "—";
}

/**
 * The bar the customer typed, as a number in 0..1.
 *
 * A half-typed field ("0." or "") is not a bar of zero: it falls back
 * to the default, because a bar of zero would promise that any score
 * at all passes. A number outside 0..1 is clamped to the range the
 * bar lives in.
 *
 * It lives here because TWO places ask the customer for the bar -- the
 * Home page's submit box and the Jobs page's new-thread dialog -- and
 * a bar that means one thing in one of them and another thing in the
 * other is not a bar.
 */
export function qualityBarValue(raw: string | number): number {
  if (typeof raw === "number") {
    return Number.isFinite(raw)
      ? Math.min(1, Math.max(0, raw))
      : DEFAULT_QUALITY_BAR;
  }
  const text = String(raw).trim();
  // A trailing "." is a customer who is STILL TYPING: "0." is not a
  // number yet, and it must not be taken to promise that any score at
  // all passes. Everything else that is not a number is the default.
  const n = text === "" || text.endsWith(".") ? NaN : Number(text);
  if (!Number.isFinite(n)) return DEFAULT_QUALITY_BAR;
  return Math.min(1, Math.max(0, n));
}

/**
 * The bar the work has to reach.
 *
 * The bar the customer set, or 0.90 when they set none. A response
 * from a control plane that does not send the bar at all falls back
 * to the same default, so the panel never invents a bar of its own.
 */
export function qualityBarOf(score: ThreadScore | null | undefined): number {
  const bar = score?.quality_bar;
  if (bar == null || !Number.isFinite(bar)) return DEFAULT_QUALITY_BAR;
  return Math.min(1, Math.max(0, bar));
}

/**
 * Whether the work met the bar.
 *
 * The server's own answer when it sends one -- it knows the bar the
 * customer set -- and the comparison of the score with the bar when
 * it does not.
 *
 * null when the job has not been scored: an unscored job has not met
 * the bar and has not missed it either, and saying either would be a
 * guess.
 */
export function meetsQualityBar(
  score: ThreadScore | null | undefined,
  value: number | null,
): boolean | null {
  if (value == null) return null;
  if (typeof score?.meets_bar === "boolean") return score.meets_bar;
  return value >= qualityBarOf(score);
}

/**
 * The score of a job, or null when the job has not been scored.
 *
 * A response with `scored: false`, or with no number in it, is an
 * UNSCORED job -- never a score of zero.
 */
export function scoredValue(score: ThreadScore | null | undefined): number | null {
  if (!score || !score.scored) return null;
  if (score.score == null || !Number.isFinite(score.score)) return null;
  return score.score;
}

/** The criteria of a score, in the order the server sent them. */
export function criteriaOf(score: ThreadScore | null | undefined): ThreadScore["criteria"] {
  return score && Array.isArray(score.criteria) ? score.criteria : [];
}
