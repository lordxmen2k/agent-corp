/**
 * The quality score of a job.
 *
 * The score is the product's own measure of the work, so it is shown
 * as it is. A low score is a low score -- it is never rounded up,
 * never hidden, and never replaced by a cheerful label. And a job
 * nobody has scored yet says so, because "not scored" and "scored
 * zero" are different facts and a zero would be a lie.
 *
 * And the score is judged against the BAR the customer set when the
 * job was opened. The customer's own words:
 *
 *   "the quality score of a job should default to 0.90 and be
 *    changeable by the user before the job is submitted. A (0.60 /
 *    1.00) for a finished job should only be acceptable if that is
 *    what is defined at the outset"
 *
 * So the big number is the score AGAINST THAT BAR -- "0.60 / 0.90"
 * for a job whose bar is 0.90 -- and one plain sentence says whether
 * the work met it. A job whose bar is 1.00 still reads "0.60 / 1.00",
 * because then that IS what was defined at the outset.
 *
 * Three states, and they are kept apart on purpose:
 *
 *  * a score -- the number, the bar it is judged against, the band,
 *    and the criteria it was judged on;
 *  * not scored yet -- nobody has looked at this job;
 *  * could not be read -- the answer never arrived, and the reason
 *    is shown. A panel that cannot say what went wrong is a panel
 *    that looks like the product has no score at all.
 *
 * The panel keeps reading the score while it is open: a job is scored
 * after it ships, so a single read on mount would say "not scored
 * yet" for most of the life of a job.
 *
 * And a criterion the brief said NOTHING about says so under its bar.
 * A product job's brief is prose, so its rubric brief declares very
 * little, and a criterion with nothing behind it is a perfect 1.0 for
 * no reason. Six perfect bars and five empty ones read exactly like
 * six perfect bars that were all measured -- so the note is shown, in
 * the muted style the panel already uses for secondary text.
 */
import React, { useCallback, useEffect, useRef, useState } from "react";
import { api, ScoreCriterion, ThreadScore } from "../lib/api";
import {
  criteriaOf,
  formatBar,
  formatScore,
  meetsQualityBar,
  qualityBarOf,
  scoreRatio,
  scoreTone,
  scoredValue,
  ScoreTone,
} from "../lib/score";

/** How often the panel re-reads the score. */
const POLL_MS = 5000;

/**
 * A criterion, plus the note that says what it did NOT measure.
 *
 * The server may add the note: a criterion the brief said nothing
 * about is a perfect 1.0 for no reason, and the customer has to be
 * able to tell a perfect measurement from an empty one.
 */
export interface Criterion extends ScoreCriterion {
  note?: string;
}

/** The colour a tone is drawn in. */
const TONE_CLASS: Record<ScoreTone, string> = {
  good: "pill-success",
  fair: "pill-amber",
  poor: "pill-danger",
};

const TONE_BAR: Record<ScoreTone, string> = {
  good: "bg-accent",
  fair: "bg-amber",
  poor: "bg-danger",
};

/**
 * The criteria, one bar each, with the note under the criterion it
 * belongs to.
 *
 * A criterion with no note looks exactly as it always did: the note is
 * only drawn when there is one, so a brief that said everything reads
 * the way it read before.
 */
export function ScoreCriteria({ criteria }: { criteria: Criterion[] }) {
  if (!criteria || criteria.length === 0) return null;
  return (
    <div className="mt-2.5 space-y-1.5">
      {criteria.map((c) => {
        const cMax = Number.isFinite(c.max) && c.max > 0 ? c.max : 1;
        const cRatio = scoreRatio(c.score, cMax);
        const cTone = scoreTone(cRatio);
        return (
          <div key={c.name}>
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] text-text-muted truncate">{c.name}</span>
              <span className="text-[11px] font-mono text-text-dim shrink-0">
                {formatScore(c.score, cMax)}
              </span>
            </div>
            <div className="h-1 rounded-full bg-card mt-0.5 overflow-hidden">
              <div
                className={`h-full ${TONE_BAR[cTone]}`}
                style={{ width: `${Math.round(cRatio * 100)}%` }}
              />
            </div>
            {c.note && (
              <div className="text-[11px] text-text-dim mt-0.5 break-words">
                {c.note}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

/**
 * The job nobody has scored yet.
 *
 * The BAR is shown, because the bar is a promise made at the outset
 * and it is still true -- but NO score is shown, because there is
 * none. "Not scored yet" and "scored zero" are different facts, and a
 * zero on this panel would be a lie.
 */
export function UnscoredJob({ score }: { score: ThreadScore | null }) {
  const bar = qualityBarOf(score);
  return (
    <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2">
      <div className="text-sm text-text-muted">Not scored yet</div>
      <div className="text-[11px] text-text-dim mt-1">
        Nobody has scored this job yet, so there is no score to show.
      </div>
      <div className="text-[11px] text-text-dim mt-1">
        The bar for this job is {formatBar(bar)} — the work has not been
        judged against it yet.
      </div>
    </div>
  );
}

/**
 * A job that HAS been scored: the number against the bar the customer
 * set, one plain sentence about that bar, and the criteria the work
 * was judged on.
 *
 * The number reads "0.60 / 0.90" for a job whose bar is 0.90. The
 * criteria keep their own maxima: each one is a measurement in its
 * own right, and it is not the job's bar.
 */
export function ScoredJob({ score }: { score: ThreadScore }) {
  const value = scoredValue(score);
  if (value == null) return null;
  const bar = qualityBarOf(score);
  const meets = meetsQualityBar(score, value);
  const max = Number.isFinite(score.max_score) ? score.max_score : 1;
  // The colour is the ratio to the BAR, because the bar is the thing
  // the work is judged against. A bar of zero has no ratio to it, so
  // the rubric's maximum stands in for it.
  const ratio = scoreRatio(value, bar > 0 ? bar : max);
  const tone = scoreTone(ratio);
  const criteria: Criterion[] = criteriaOf(score);

  return (
    <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2.5">
      <div className="flex items-center gap-2 flex-wrap">
        <span className={`pill ${TONE_CLASS[tone]}`}>{score.band || "unbanded"}</span>
        <span className="font-mono text-sm text-text">{formatScore(value, bar)}</span>
        <span className="text-[11px] text-text-dim">the bar you set</span>
      </div>

      <div className="text-[11px] text-text-muted mt-1">
        {meets
          ? "This work meets the bar you set."
          : "This work is below the bar you set."}
      </div>

      {criteria.length > 0 && <ScoreCriteria criteria={criteria} />}
    </div>
  );
}

export function ScorePanel({ threadId }: { threadId: string }) {
  const [score, setScore] = useState<ThreadScore | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const alive = useRef(true);

  const load = useCallback(async () => {
    try {
      const s = await api.threadScore(threadId);
      if (!alive.current) return;
      setScore(s);
      setError(null);
    } catch (e: unknown) {
      if (!alive.current) return;
      // The score is gone, but the REASON is not: it is shown, so a
      // missing key never looks like a missing score.
      setScore(null);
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

  const value = scoredValue(score);

  return (
    <div className="mt-5">
      <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">
        Quality score
      </div>

      {loading && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2 text-sm text-text-dim">
          Scoring this job…
        </div>
      )}

      {!loading && error && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2">
          <div className="text-sm text-text-muted">
            The quality score could not be read.
          </div>
          <div className="text-[11px] text-text-dim mt-1 break-words">{error}</div>
        </div>
      )}

      {!loading && !error && value == null && <UnscoredJob score={score} />}

      {!loading && !error && value != null && score && (
        <ScoredJob score={score} />
      )}
    </div>
  );
}
