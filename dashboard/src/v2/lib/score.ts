/**
 * How the quality score of a job is presented.
 *
 * The score is the product's own measure of the work, so it is shown
 * as it is: a low score is a low score, and a job nobody has scored
 * yet is NOT a job with a score of zero. The two are different facts
 * and the UI has to keep them apart.
 *
 * This file holds the arithmetic and the wording rules only -- no
 * React -- so the rules can be tested on their own.
 */
import type { ThreadScore } from "./api";

export type ScoreTone = "good" | "fair" | "poor";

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
