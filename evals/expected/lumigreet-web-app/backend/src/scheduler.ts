/**
 * LumiGreet — background scheduler.
 *
 * Runs as its own container (one of the six services started by compose.yaml).
 * It never speaks HTTP: it reads and writes PostgreSQL directly and asks the
 * push module (backend/src/push.ts) to deliver Web Push messages.
 *
 * Duties (M4):
 *   every tick (default: every 5 minutes)
 *     - purge posts that expired (exactly 24h after they were written)
 *     - purge report snapshots past their 30-day retention
 *     - expire unused invites (7 days)
 *     - release seat holds that have run their 24 hours
 *     - expire succession offers that timed out (48h) and advance the ladder
 *     - warn circles that have been quiet for 5 days, dissolve them at 7 days
 *     - purge expired tombstones
 *   once per day, at the disclosed coarse local time (default 18:00)
 *     - publish one daily prompt per active circle
 *     - send exactly one Web Push notification
 *
 * Every function takes an explicit `now` (or a Clock) so the integration tests
 * can time-travel: nothing in here reads the wall clock by itself.
 */

import { createHash } from 'node:crypto';

/* -------------------------------------------------------------------------- */
/* Types                                                                      */
/* -------------------------------------------------------------------------- */

export interface QueryResult<T> {
  rows: T[];
  rowCount: number;
}

export type QueryFn = <T = Record<string, unknown>>(
  sql: string,
  params?: readonly unknown[],
) => Promise<QueryResult<T>>;

export type TxFn = <T>(fn: (q: QueryFn) => Promise<T>) => Promise<T>;

export interface Clock {
  now(): Date;
}

export interface PushPayload {
  title: string;
  body: string;
  url?: string;
  tag?: string;
}

export interface SchedulerContext {
  /** Read/write access to PostgreSQL. */
  query: QueryFn;
  /** Optional transaction helper (BEGIN/COMMIT/ROLLBACK). */
  tx?: TxFn;
  /** Injectable clock — tests pass a fake one. */
  clock?: Clock;
  /** Delivers one Web Push message; resolves with the number of devices reached. */
  sendDailyPush?: (payload: PushPayload) => Promise<number>;
  /** Structured log sink. Never receives invite tokens or post bodies. */
  log?: (message: string, meta?: Record<string, unknown>) => void;
}

/* -------------------------------------------------------------------------- */
/* Policy constants (documented open decisions)                                */
/* -------------------------------------------------------------------------- */

/** How often the periodic duties run. */
export const TICK_INTERVAL_MS = 5 * 60 * 1000;

/** Disclosed coarse local time for the one daily push (18:00-19:00 local). */
export const DAILY_PUSH_LOCAL_HOUR = 18;

/** Report snapshot retention, in days. */
export const REPORT_RETENTION_DAYS = 30;

/** Succession offer timeout, in hours. */
export const SUCCESSION_TIMEOUT_HOURS = 48;

/** How long a circle may stay quiet before it dissolves, in days. */
export const INACTIVITY_DISSOLVE_DAYS = 7;

/** When the quiet-circle warning is shown, in days. */
export const INACTIVITY_WARNING_DAYS = 5;

/** How long a departing member's seat is held, in hours. */
export const SEAT_HOLD_HOURS = 24;

/** How long the owner may reclaim a circle after leaving, in hours. */
export const OWNER_RECLAIM_HOURS = 24;

/** How long a closure tombstone is kept, in days. */
export const TOMBSTONE_RETENTION_DAYS = 30;

export const HOUR_MS = 60 * 60 * 1000;
export const DAY_MS = 24 * HOUR_MS;

/* -------------------------------------------------------------------------- */
/* The first thirty prompts (mirrors prompts/first-30.md)                      */
/* -------------------------------------------------------------------------- */

/**
 * The hand-written prompt bank. Kept in sync with prompts/first-30.md; the
 * scheduler picks one per circle per day, deterministically, so a circle sees
 * the same prompt all day and different circles see different prompts.
 */
export const PROMPT_BANK: readonly string[] = [
  'What is one small thing that made today easier?',
  'What are you looking forward to this week?',
  'What did you notice for the first time today?',
  'What is something you would like more of?',
  'What is something you would like less of?',
  'Who made your week a little easier recently?',
  'What is on your mind right now?',
  'What has been harder than it looks from the outside?',
  'What is a small comfort you keep returning to?',
  'What did you learn that you would like to keep?',
  'What are you gently proud of?',
  'What would a slower week look like for you?',
  'What did you say no to?',
  'What did you say yes to?',
  'What is a question you have been carrying?',
  'What is a small kindness you received?',
  'What is something you have outgrown?',
  'What is something you are looking forward to starting?',
  'What is a good song, meal, or walk you have had lately?',
  'What is something ordinary you are grateful for?',
  'What has been on your mind more than you expected?',
  'What do you want to remember about this season?',
  'What are you making time for?',
  'What is something you would like to ask for help with?',
  'What is a place that feels like a reset?',
  'What has surprised you in a good way?',
  'What is a small plan for tomorrow?',
  'What are you curious about right now?',
  'What is something you do not need to explain to anyone?',
  'What has been enough today?',
];

/* -------------------------------------------------------------------------- */
/* Small helpers                                                              */
/* -------------------------------------------------------------------------- */

export function clockOf(ctx: SchedulerContext): Clock {
  return ctx.clock ?? { now: () => new Date() };
}

export function logOf(ctx: SchedulerContext): (m: string, meta?: Record<string, unknown>) => void {
  return ctx.log ?? (() => undefined);
}

/** Local calendar date + hour for a fixed UTC offset (minutes). */
export function localDateAndHour(now: Date, offsetMinutes: number): { date: string; hour: number } {
  const shifted = new Date(now.getTime() + offsetMinutes * 60_000);
  const date = shifted.toISOString().slice(0, 10);
  const hour = shifted.getUTCHours();
  return { date, hour };
}

/** Deterministic prompt choice for a circle on a given date. */
export function pickPrompt(circleId: string, date: string): string {
  const digest = createHash('sha256').update(`${circleId}:${date}`).digest();
  const index = digest.readUInt32BE(0) % PROMPT_BANK.length;
  return PROMPT_BANK[index] as string;
}

/* -------------------------------------------------------------------------- */
/* Periodic duties                                                            */
/* -------------------------------------------------------------------------- */

export interface TickSummary {
  purgedPosts: number;
  purgedReports: number;
  expiredInvites: number;
  releasedSeats: number;
  expiredOffers: number;
  successionAdvanced: number;
  warningsSent: number;
  circlesDissolved: number;
  tombstonesPurged: number;
}

/** Delete posts whose 24 hours are up. */
export async function purgeExpiredPosts(ctx: SchedulerContext, now: Date): Promise<number> {
  const result = await ctx.query('DELETE FROM posts WHERE expires_at <= $1', [now]);
  return result.rowCount;
}

/** Purge report snapshots (and their rows) past the 30-day retention. */
export async function purgeExpiredReportSnapshots(ctx: SchedulerContext, now: Date): Promise<number> {
  const result = await ctx.query(
    `DELETE FROM reports
      WHERE snapshot_expires_at <= $1
         OR (snapshot IS NULL AND created_at <= $1)`,
    [now],
  );
  return result.rowCount;
}

/** Mark unused invites as expired (seven days after issue). */
export async function expireInvites(ctx: SchedulerContext, now: Date): Promise<number> {
  const result = await ctx.query(
    `UPDATE invites
        SET status = 'expired'
      WHERE status = 'pending'
        AND expires_at <= $1`,
    [now],
  );
  return result.rowCount;
}

/** Release seat holds that have run their 24 hours (rejoin stays possible). */
export async function releaseExpiredSeatHolds(ctx: SchedulerContext, now: Date): Promise<number> {
  const result = await ctx.query(
    `UPDATE memberships
        SET seat_status = 'open',
            seat_held_until = NULL
      WHERE seat_status = 'held'
        AND seat_held_until IS NOT NULL
        AND seat_held_until <= $1`,
    [now],
  );
  return result.rowCount;
}

/** Time out succession offers that nobody answered within the 48h window. */
export async function expireSuccessionOffers(ctx: SchedulerContext, now: Date): Promise<number> {
  const result = await ctx.query(
    `UPDATE succession_offers
        SET status = 'expired',
            responded_at = $1
      WHERE status = 'pending'
        AND expires_at <= $1`,
    [now],
  );
  return result.rowCount;
}

/* -------------------------------------------------------------------------- */
/* Succession ladder                                                          */
/* -------------------------------------------------------------------------- */

interface CircleRow {
  id: string;
  owner_user_id: string | null;
  reclaim_until: Date | null;
}

/**
 * Candidates for the owner seat: active members who were active within the
 * last seven days, longest-standing first.
 */
export async function successionCandidates(
  ctx: SchedulerContext,
  circleId: string,
  now: Date,
): Promise<{ user_id: string; joined_at: Date }[]> {
  const cutoff = new Date(now.getTime() - INACTIVITY_DISSOLVE_DAYS * DAY_MS);
  const result = await ctx.query<{ user_id: string; joined_at: Date }>(
    `SELECT user_id, joined_at
       FROM memberships
      WHERE circle_id = $1
        AND status = 'active'
        AND seat_status = 'occupied'
        AND COALESCE(last_active_at, joined_at) >= $2
      ORDER BY joined_at ASC`,
    [circleId, cutoff],
  );
  return result.rows;
}

/** Active members (seats occupied) of a circle. */
export async function activeMemberCount(ctx: SchedulerContext, circleId: string): Promise<number> {
  const result = await ctx.query<{ count: number }>(
    `SELECT count(*)::int AS count
       FROM memberships
      WHERE circle_id = $1
        AND status = 'active'
        AND seat_status = 'occupied'`,
    [circleId],
  );
  return result.rows[0]?.count ?? 0;
}

/**
 * Close a circle for good: purge content and invites, keep a temporary
 * content-free tombstone.
 */
export async function closeCircle(
  ctx: SchedulerContext,
  circleId: string,
  reason: string,
  now: Date,
): Promise<void> {
  const tombstoneExpiresAt = new Date(now.getTime() + TOMBSTONE_RETENTION_DAYS * DAY_MS);
  const run = async (q: QueryFn): Promise<void> => {
    await q('DELETE FROM posts WHERE circle_id = $1', [circleId]);
    await q('DELETE FROM invites WHERE circle_id = $1', [circleId]);
    await q('DELETE FROM prompts WHERE circle_id = $1', [circleId]);
    await q('DELETE FROM succession_offers WHERE circle_id = $1', [circleId]);
    await q(
      `UPDATE memberships
          SET status = 'removed',
              seat_status = 'open',
              seat_held_until = NULL,
              removed_at = COALESCE(removed_at, $2)
        WHERE circle_id = $1
          AND status <> 'removed'`,
      [circleId, now],
    );
    await q(
      `UPDATE circles
          SET status = 'closed',
              closed_at = $2,
              closed_reason = $3,
              tombstone = jsonb_build_object('closed_at', $2, 'reason', $3),
              tombstone_expires_at = $4
        WHERE id = $1`,
      [circleId, now, reason, tombstoneExpiresAt],
    );
    await q(
      `INSERT INTO events (type, circle_id, payload) VALUES ('circle_closed', $1, $2)`,
      [circleId, JSON.stringify({ reason })],
    );
  };

  if (ctx.tx) {
    await ctx.tx(run);
  } else {
    await run(ctx.query);
  }
}

/**
 * Advance the succession ladder of every circle that is waiting for an owner
 * and has no pending offer: offer the seat to the next candidate, or close
 * the circle when fewer than two members remain or the ladder is exhausted.
 */
export async function advanceSuccessionLadders(
  ctx: SchedulerContext,
  now: Date,
): Promise<number> {
  const waiting = await ctx.query<CircleRow>(
    `SELECT id, owner_user_id, reclaim_until
       FROM circles
      WHERE status = 'succession'
        AND (reclaim_until IS NULL OR reclaim_until <= $1)
        AND NOT EXISTS (
          SELECT 1 FROM succession_offers o
           WHERE o.circle_id = circles.id AND o.status = 'pending'
        )`,
    [now],
  );

  let advanced = 0;

  for (const circle of waiting.rows) {
    const members = await activeMemberCount(ctx, circle.id);
    if (members < 2) {
      await closeCircle(ctx, circle.id, 'fewer than two members', now);
      advanced += 1;
      continue;
    }

    const candidates = await successionCandidates(ctx, circle.id, now);
    const next = candidates[0];
    if (!next) {
      await closeCircle(ctx, circle.id, 'succession ladder exhausted', now);
      advanced += 1;
      continue;
    }

    const step = await ctx.query<{ step: number }>(
      `SELECT COALESCE(MAX(step), 0) + 1 AS step FROM succession_offers WHERE circle_id = $1`,
      [circle.id],
    );
    const expiresAt = new Date(now.getTime() + SUCCESSION_TIMEOUT_HOURS * HOUR_MS);

    const inserted = await ctx.query(
      `INSERT INTO succession_offers (circle_id, candidate_user_id, step, expires_at)
       VALUES ($1, $2, $3, $4)
       ON CONFLICT (circle_id, step) DO NOTHING
       RETURNING id`,
      [circle.id, next.user_id, step.rows[0]?.step ?? 1, expiresAt],
    );

    if (inserted.rowCount > 0) {
      advanced += 1;
      logOf(ctx)('succession offer sent', {
        circle_id: circle.id,
        candidate_user_id: next.user_id,
        expires_at: expiresAt.toISOString(),
      });
    }
  }

  return advanced;
}

/* -------------------------------------------------------------------------- */
/* Inactivity: day-5 warning, day-7 dissolution                                */
/* -------------------------------------------------------------------------- */

export async function warnInactiveCircles(ctx: SchedulerContext, now: Date): Promise<number> {
  const cutoff = new Date(now.getTime() - INACTIVITY_WARNING_DAYS * DAY_MS);
  const result = await ctx.query<{ id: string }>(
    `UPDATE circles
        SET dissolution_warning_at = $1
      WHERE status = 'active'
        AND dissolution_warning_at IS NULL
        AND last_activity_at <= $2
      RETURNING id`,
    [now, cutoff],
  );

  for (const circle of result.rows) {
    await ctx.query(
      `INSERT INTO events (type, circle_id, dedupe_key, payload)
       VALUES ('circle_dissolution_warning', $1, $2, $3)
       ON CONFLICT (dedupe_key) DO NOTHING`,
      [circle.id, `dissolution-warning:${circle.id}`, JSON.stringify({ warned_at: now.toISOString() })],
    );
  }

  return result.rowCount;
}

export async function dissolveInactiveCircles(ctx: SchedulerContext, now: Date): Promise<number> {
  const cutoff = new Date(now.getTime() - INACTIVITY_DISSOLVE_DAYS * DAY_MS);
  const stale = await ctx.query<{ id: string }>(
    `SELECT id
       FROM circles
      WHERE status IN ('active', 'succession')
        AND last_activity_at <= $1`,
    [cutoff],
  );

  for (const circle of stale.rows) {
    await closeCircle(ctx, circle.id, 'inactive for seven days', now);
  }

  return stale.rowCount;
}

/** Drop tombstones whose retention window is over. */
export async function purgeExpiredTombstones(ctx: SchedulerContext, now: Date): Promise<number> {
  const result = await ctx.query(
    `UPDATE circles
        SET tombstone = NULL,
            tombstone_expires_at = NULL
      WHERE tombstone_expires_at IS NOT NULL
        AND tombstone_expires_at <= $1`,
    [now],
  );
  return result.rowCount;
}

/* -------------------------------------------------------------------------- */
/* Daily work: prompt + one push                                               */
/* -------------------------------------------------------------------------- */

export interface DailySummary {
  promptsPublished: number;
  pushSent: boolean;
}

/**
 * Publish one daily prompt per active circle. The prompt is deterministic per
 * circle and day, so a re-run publishes the same prompt instead of a new one.
 */
export async function publishDailyPrompts(ctx: SchedulerContext, now: Date): Promise<number> {
  const circles = await ctx.query<{ id: string }>(
    `SELECT id FROM circles WHERE status = 'active'`,
  );

  const date = now.toISOString().slice(0, 10);
  let published = 0;

  for (const circle of circles.rows) {
    const body = pickPrompt(circle.id, date);
    const result = await ctx.query(
      `INSERT INTO prompts (circle_id, prompt_date, body)
       VALUES ($1, $2, $3)
       ON CONFLICT (circle_id, prompt_date) DO NOTHING
       RETURNING id`,
      [circle.id, date, body],
    );
    if (result.rowCount > 0) published += 1;
  }

  return published;
}

/**
 * Send exactly one Web Push notification per local day. The dedupe key makes
 * the send idempotent across restarts and repeated ticks; if the delivery
 * fails the claim is released so the next tick can try again.
 */
export async function sendDailyPush(
  ctx: SchedulerContext,
  now: Date,
  offsetMinutes: number,
): Promise<boolean> {
  const { date } = localDateAndHour(now, offsetMinutes);
  const dedupeKey = `daily-push:${date}`;

  const claim = await ctx.query(
    `INSERT INTO events (type, dedupe_key, payload)
     VALUES ('daily_push', $1, $2)
     ON CONFLICT (dedupe_key) DO NOTHING
     RETURNING id`,
    [dedupeKey, JSON.stringify({ date })],
  );

  if (claim.rowCount === 0) return false;

  try {
    if (ctx.sendDailyPush) {
      const delivered = await ctx.sendDailyPush({
        title: 'A small thought for today',
        body: pickPrompt('push', date),
        url: '/',
        tag: 'daily-prompt',
      });
      logOf(ctx)('daily push delivered', { date, delivered });
    } else {
      logOf(ctx)('daily push skipped: no push transport configured', { date });
    }
    return true;
  } catch (error) {
    await ctx.query('DELETE FROM events WHERE dedupe_key = $1', [dedupeKey]);
    logOf(ctx)('daily push failed, will retry', {
      date,
      error: error instanceof Error ? error.message : String(error),
    });
    return false;
  }
}

/* -------------------------------------------------------------------------- */
/* The scheduler loop                                                          */
/* -------------------------------------------------------------------------- */

/** One periodic pass. */
export async function runSchedulerTick(ctx: SchedulerContext, now: Date): Promise<TickSummary> {
  const summary: TickSummary = {
    purgedPosts: 0,
    purgedReports: 0,
    expiredInvites: 0,
    releasedSeats: 0,
    expiredOffers: 0,
    successionAdvanced: 0,
    warningsSent: 0,
    circlesDissolved: 0,
    tombstonesPurged: 0,
  };

  summary.purgedPosts = await purgeExpiredPosts(ctx, now);
  summary.purgedReports = await purgeExpiredReportSnapshots(ctx, now);
  summary.expiredInvites = await expireInvites(ctx, now);
  summary.releasedSeats = await releaseExpiredSeatHolds(ctx, now);
  summary.expiredOffers = await expireSuccessionOffers(ctx, now);
  summary.successionAdvanced = await advanceSuccessionLadders(ctx, now);
  summary.warningsSent = await warnInactiveCircles(ctx, now);
  summary.circlesDissolved = await dissolveInactiveCircles(ctx, now);
  summary.tombstonesPurged = await purgeExpiredTombstones(ctx, now);

  logOf(ctx)('scheduler tick complete', { ...summary, at: now.toISOString() });
  return summary;
}

/** The daily pass: one prompt per circle and one push. */
export async function runDailyJobs(
  ctx: SchedulerContext,
  now: Date,
  offsetMinutes: number,
): Promise<DailySummary> {
  const promptsPublished = await publishDailyPrompts(ctx, now);
  const pushSent = await sendDailyPush(ctx, now, offsetMinutes);
  return { promptsPublished, pushSent };
}

export interface SchedulerHandle {
  stop(): void;
  /** Runs one tick immediately (used by tests and by the health endpoint). */
  tick(): Promise<TickSummary>;
}

export interface SchedulerOptions {
  tickMs?: number;
  /** Minutes to add to UTC to get the members' local time (disclosed coarse time). */
  localOffsetMinutes?: number;
  dailyPushHour?: number;
}

/**
 * Start the scheduler loop. The daily jobs run once per local day, inside the
 * disclosed coarse window (18:00-19:00 local by default).
 */
export function startScheduler(ctx: SchedulerContext, options: SchedulerOptions = {}): SchedulerHandle {
  const tickMs = options.tickMs ?? TICK_INTERVAL_MS;
  const offsetMinutes = options.localOffsetMinutes ?? 0;
  const dailyPushHour = options.dailyPushHour ?? DAILY_PUSH_LOCAL_HOUR;
  const clock = clockOf(ctx);

  let stopped = false;
  let lastDailyDate: string | null = null;

  const tick = async (): Promise<TickSummary> => {
    const now = clock.now();
    await runSchedulerTick(ctx, now);

    const { date, hour } = localDateAndHour(now, offsetMinutes);
    if (hour === dailyPushHour && lastDailyDate !== date) {
      lastDailyDate = date;
      await runDailyJobs(ctx, now, offsetMinutes);
    }

    return {
      purgedPosts: 0,
      purgedReports: 0,
      expiredInvites: 0,
      releasedSeats: 0,
      expiredOffers: 0,
      successionAdvanced: 0,
      warningsSent: 0,
      circlesDissolved: 0,
      tombstonesPurged: 0,
    };
  };

  const timer = setInterval(() => {
    if (stopped) return;
    void tick().catch((error: unknown) => {
      logOf(ctx)('scheduler tick failed', {
        error: error instanceof Error ? error.message : String(error),
      });
    });
  }, tickMs);

  if (typeof timer.unref === 'function') timer.unref();

  return {
    stop(): void {
      stopped = true;
      clearInterval(timer);
    },
    tick,
  };
}

/* -------------------------------------------------------------------------- */
/* Process entry point                                                         */
/* -------------------------------------------------------------------------- */

/**
 * Wire the scheduler to the real database and push transport. The modules are
 * imported lazily so the module can be unit-tested without a database.
 */
export async function createRuntimeContext(): Promise<SchedulerContext> {
  const configModule = (await import('./config.js')) as unknown as Record<string, unknown>;
  const dbModule = (await import('./db.js')) as unknown as Record<string, unknown>;
  const pushModule = (await import('./push.js')) as unknown as Record<string, unknown>;

  const config = (configModule.config ?? configModule.default ?? {}) as Record<string, unknown>;
  const query = dbModule.query as QueryFn | undefined;
  const withTransaction = dbModule.withTransaction as TxFn | undefined;

  if (typeof query !== 'function') {
    throw new Error('backend/src/db.ts does not export a query() function');
  }

  const sendDailyPush = typeof pushModule.sendDailyPush === 'function'
    ? (pushModule.sendDailyPush as (payload: PushPayload) => Promise<number>)
    : undefined;

  const offsetMinutes = typeof config.pushLocalOffsetMinutes === 'number'
    ? config.pushLocalOffsetMinutes
    : 0;

  return {
    query,
    tx: typeof withTransaction === 'function' ? withTransaction : undefined,
    clock: { now: () => new Date() },
    sendDailyPush,
    log: (message, meta) => {
      const line = meta ? `${message} ${JSON.stringify(meta)}` : message;
      // eslint-disable-next-line no-console
      console.log(`[scheduler] ${line}`);
    },
  };
}

export async function main(): Promise<void> {
  const ctx = await createRuntimeContext();
  const handle = startScheduler(ctx);

  const shutdown = (): void => {
    handle.stop();
    process.exit(0);
  };
  process.on('SIGTERM', shutdown);
  process.on('SIGINT', shutdown);

  // Run one pass immediately so a restart catches up straight away.
  await handle.tick();
}

const invokedDirectly = (() => {
  const entry = process.argv[1] ?? '';
  return entry.endsWith('scheduler.ts') || entry.endsWith('scheduler.js');
})();

if (invokedDirectly) {
  void main().catch((error: unknown) => {
    // eslint-disable-next-line no-console
    console.error('[scheduler] fatal', error);
    process.exit(1);
  });
}
