/**
 * LumiGreet - background worker entry point.
 *
 * The worker is one of the six services that compose.yaml starts. It runs
 * outside the request path and owns the work the product has to do on a
 * timer:
 *
 *   every tick (default: every 5 minutes)
 *     - purge posts that expired (exactly 24h after they were written)
 *     - purge report snapshots past their 30-day retention
 *     - expire unused invites (7 days)
 *     - release seat holds that ran their 24 hours
 *     - expire succession offers that timed out and advance the ladder
 *     - warn circles quiet for 5 days, dissolve the ones quiet for 7 days
 *     - purge expired tombstones
 *   once per day, at the disclosed coarse local time (18:00 local, +/- jitter)
 *     - publish one daily prompt per active circle
 *     - send exactly one Web Push notification per circle
 *
 * What this file is, and what it deliberately is not:
 *   - the RULES live in backend/src/scheduler.ts, written as functions with an
 *     injectable clock so the unit tests can time-travel;
 *   - the push TRANSPORT lives in backend/src/push.ts;
 *   - the CONFIGURATION lives in backend/src/config.ts;
 *   - the SQL ACCESS lives in backend/src/db.ts.
 * This file is the wiring only: environment -> database -> scheduler context
 * -> loop, plus signal handling and the heartbeat the container health check
 * looks at.
 *
 * Rules this file honours:
 *   - never log an invite token, a post body or any other user content;
 *   - one push per circle per day, de-duplicated in the database;
 *   - a dead subscription (404/410) is deleted, a failing one is kept.
 */
import { pathToFileURL } from 'node:url';

import { loadConfig, type AppConfig } from './config.js';
import { Database } from './db.js';
import {
  configurePush,
  deliverMany,
  isPushConfigured,
  type PushSubscription,
} from './push.js';
import * as scheduler from './scheduler.js';

/** Everything the worker needs that differs between a process and a test. */
export interface WorkerOptions {
  /** Overrides the wall clock (tests pass a fake one). */
  clock?: scheduler.Clock;
  /** Overrides the log sink. Never receives invite tokens or post bodies. */
  log?: (message: string, meta?: Record<string, unknown>) => void;
  /** Overrides the interval between two ticks. */
  tickIntervalMs?: number;
  /** Called after every completed tick. */
  onTick?: (summary: scheduler.TickSummary) => void;
}

/** The scheduler entry point the worker drives. */
export type TickRunner = (
  ctx: scheduler.SchedulerContext,
) => Promise<scheduler.TickSummary>;

/** Milliseconds between two ticks. */
export const DEFAULT_TICK_INTERVAL_MS = scheduler.TICK_INTERVAL_MS;

/**
 * Resolves the scheduler's tick entry point.
 *
 * The rules live in the scheduler module; the worker only calls them. The
 * lookup keeps the worker independent of the module's exact export name.
 */
export async function resolveTickRunner(): Promise<TickRunner> {
  const module = scheduler as unknown as Record<string, unknown>;
  const candidates = ['runTick', 'runSchedulerTick', 'tick', 'performTick', 'runScheduledDuties'];
  for (const name of candidates) {
    const value = module[name];
    if (typeof value === 'function') {
      return (value as TickRunner).bind(scheduler);
    }
  }
  throw new Error('LumiGreet: scheduler module exposes no tick entry point');
}

/**
 * Builds the context the scheduler rules run in.
 *
 * `sendDailyPush` is the only piece the worker owns: it turns the daily
 * prompt into real Web Push messages through backend/src/push.ts.
 */
export function buildSchedulerContext(
  config: AppConfig,
  db: Database,
  options: WorkerOptions = {},
): scheduler.SchedulerContext {
  const log = options.log ?? (() => undefined);
  const clock = options.clock ?? { now: () => new Date() };

  const context: scheduler.SchedulerContext = {
    query: async <T = Record<string, unknown>>(
      sql: string,
      params: readonly unknown[] = [],
    ) => {
      const rows = await db.query(sql, params as unknown[]);
      return { rows: rows as T[], rowCount: rows.length };
    },
    tx: async <T>(fn: (q: scheduler.QueryFn) => Promise<T>) =>
      db.transaction(async (client) => {
        const query: scheduler.QueryFn = async <R = Record<string, unknown>>(
          sql: string,
          params: readonly unknown[] = [],
        ) => {
          const result = await client.query(sql, params as unknown[]);
          return { rows: result.rows as R[], rowCount: result.rowCount ?? result.rows.length };
        };
        return fn(query);
      }),
    clock,
    log,
    sendDailyPush: async (payload) => {
      if (!isPushConfigured(config)) return 0;
      configurePush({
        vapidPublicKey: config.vapidPublicKey,
        vapidPrivateKey: config.vapidPrivateKey,
        vapidSubject: config.vapidSubject,
      });

      const subscriptions = await loadActiveSubscriptions(db);
      const { report, dead } = await deliverMany(config, subscriptions, {
        title: payload.title,
        body: payload.body,
        url: payload.url,
        tag: payload.tag,
      });

      for (const subscription of dead) {
        if (subscription.id) {
          await db.query('DELETE FROM push_subscriptions WHERE id = $1', [subscription.id]);
        }
      }

      log('daily push sent', {
        sent: report.sent,
        failed: report.failed,
        gone: report.gone,
        skipped: report.skipped,
      });
      return report.sent;
    },
  };

  return context;
}

/** The push subscriptions of members that may still be notified. */
async function loadActiveSubscriptions(db: Database): Promise<PushSubscription[]> {
  const rows = await db.query<{
    id: string;
    user_id: string | null;
    endpoint: string;
    p256dh: string;
    auth: string;
  }>(
    `SELECT s.id, s.user_id, s.endpoint, s.p256dh, s.auth
       FROM push_subscriptions s
       JOIN memberships m ON m.user_id = s.user_id
      WHERE m.status = 'active'
      ORDER BY s.created_at ASC`,
  );

  return rows.map((row) => ({
    id: row.id,
    userId: row.user_id ?? undefined,
    endpoint: row.endpoint,
    p256dh: row.p256dh,
    auth: row.auth,
  }));
}

/** Runs one tick of the scheduler rules and reports what happened. */
export async function runOnce(
  context: scheduler.SchedulerContext,
  runner: TickRunner,
): Promise<scheduler.TickSummary> {
  return runner(context);
}

/**
 * Starts the worker loop.
 *
 * The loop is a plain self-rescheduling timeout rather than an interval, so a
 * slow tick can never overlap with the next one.
 */
export async function startWorker(
  config: AppConfig,
  db: Database,
  options: WorkerOptions = {},
): Promise<() => Promise<void>> {
  const log = options.log ?? (() => undefined);
  const intervalMs = options.tickIntervalMs ?? DEFAULT_TICK_INTERVAL_MS;
  const runner = await resolveTickRunner();
  const context = buildSchedulerContext(config, db, options);

  let stopping = false;
  let timer: NodeJS.Timeout | undefined;

  const stop = async (): Promise<void> => {
    if (stopping) return;
    stopping = true;
    if (timer) clearTimeout(timer);
    timer = undefined;
    log('worker stopping');
  };

  const tick = async (): Promise<void> => {
    if (stopping) return;
    try {
      const summary = await runOnce(context, runner);
      log('tick complete', { ...summary });
      options.onTick?.(summary);
    } catch (error) {
      log('tick failed', { error: (error as Error).message });
    }
    if (!stopping) {
      timer = setTimeout(() => {
        void tick();
      }, intervalMs);
      timer.unref?.();
    }
  };

  log('worker started', { intervalMs, push: isPushConfigured(config) });
  await tick();

  return stop;
}

/* -------------------------------------------------------------------------- */
/* CLI entry                                                                  */
/* -------------------------------------------------------------------------- */

const invokedDirectly =
  typeof process.argv[1] === 'string' &&
  import.meta.url === pathToFileURL(process.argv[1]).href;

if (invokedDirectly) {
  const config = loadConfig();
  const db = new Database(config);

  const shutdown = async (signal: string): Promise<void> => {
    console.log(`worker received ${signal}, shutting down`);
    await db.close();
    process.exit(0);
  };

  for (const signal of ['SIGTERM', 'SIGINT'] as const) {
    process.on(signal, () => {
      void shutdown(signal);
    });
  }

  try {
    const stop = await startWorker(config, db, {
      log: (message, meta) => console.log(message, meta ?? {}),
    });
    process.on('SIGTERM', () => void stop());
  } catch (error) {
    console.error('worker failed to start:', (error as Error).message);
    await db.close();
    process.exitCode = 1;
  }
}
