/**
 * How the quality score is presented.
 *
 * The rule these tests protect: an unscored job is NOT a job with a
 * score of zero, and a low score is shown as a low score.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import type { ThreadScore } from "../src/v2/lib/api.ts";
import { criteriaOf, formatScore, scoreRatio, scoreTone, scoredValue } from "../src/v2/lib/score.ts";

function score(over: Partial<ThreadScore> = {}): ThreadScore {
  return {
    score: 0.82,
    max_score: 1,
    band: "strong",
    criteria: [],
    scored: true,
    ...over,
  };
}

test("the ratio is the score over the maximum, clamped", () => {
  assert.equal(scoreRatio(0.82, 1), 0.82);
  assert.equal(scoreRatio(1.5, 1), 1);
  assert.equal(scoreRatio(-1, 1), 0);
  assert.equal(scoreRatio(0.5, 0), 0);
});

test("the tone follows the ratio", () => {
  assert.equal(scoreTone(0.9), "good");
  assert.equal(scoreTone(0.75), "good");
  assert.equal(scoreTone(0.6), "fair");
  assert.equal(scoreTone(0.5), "fair");
  assert.equal(scoreTone(0.2), "poor");
});

test("the score reads as a number over the maximum", () => {
  assert.equal(formatScore(0.82, 1), "0.82 / 1.00");
  assert.equal(formatScore(0, 1), "0.00 / 1.00");
});

test("an unscored job has no score -- and it is never zero", () => {
  assert.equal(scoredValue(score({ scored: false, score: null })), null);
  assert.equal(scoredValue(score({ scored: false, score: 0 })), null);
  assert.equal(scoredValue(null), null);
  assert.equal(scoredValue(undefined), null);
});

test("a scored job keeps its number, low or high", () => {
  assert.equal(scoredValue(score({ score: 0.42 })), 0.42);
  assert.equal(scoredValue(score({ score: 0 })), 0);
  assert.equal(scoredValue(score({ scored: true, score: null })), null);
});

test("the criteria are the ones the server sent", () => {
  const s = score({ criteria: [{ name: "clarity", score: 0.9, max: 1 }] });
  assert.equal(criteriaOf(s).length, 1);
  assert.equal(criteriaOf(s)[0].name, "clarity");
  assert.deepEqual(criteriaOf(null), []);
  const broken = { ...score(), criteria: undefined } as unknown as ThreadScore;
  assert.deepEqual(criteriaOf(broken), []);
});
