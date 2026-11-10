/**
 * LumiGreet - the API process.
 *
 * This file is the composition root of the backend: it turns the environment
 * into a configured Fastify instance and wires the pieces together.
 *
 *   config.ts -> the validated environment
 *   db.ts     -> the connection pool and the migration runner
 *   domain.ts -> the rules (pure functions)
 *   routes.ts -> the HTTP surface
 *   push.ts   -> the optional web-push delivery
 *
 * What this file is responsible for:
 *   * binding 0.0.0.0 so the process can live behind the Caddy container;
 *   * serving the built PWA (index.html shell, manifest, icon, styles and
 *     scripts) with cache rules that a revised shell can actually reach;
 *   * keeping secrets out of the log;
 *   * a graceful shutdown that closes the HTTP server before the pool.
 *
 * Two things this file deliberately does NOT do:
 *   * it never changes the schema at boot. The schema is applied by the
 *     one-shot `migrate` container (`npm run migrate`), so several API
 *     replicas can start at the same time without racing each other. Pass
 *     `--migrate` to run the migrations once before serving anyway.
 *   * it never throttles the static assets. A school sits behind one NAT
 *     address, so a global limiter would punish the whole school. The
 *     limiter below only covers the mutating API calls.
 *
 * Health endpoints (the compose file points its health check here):
 *   GET /healthz - liveness; answers as long as the process is up.
 *   GET /readyz  - readiness; also checks that the database answers.
 *   GET /api/health - the same liveness answer under the API prefix.
 */

import Fastify, { type FastifyBaseLogger, type FastifyInstance } from 'fastify';
import cookie from '@fastify/cookie';
import helmet from '@fastify/helmet';
import fastifyStatic from '@fastify/static';
import { randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import { extname, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

import { loadConfig, type AppConfig } from './config.js';
import { Database, runMigrations } from './db.js';
import { systemClock, type Clock } from './domain.js';
import { registerRoutes, type PushSender, type RouteDeps } from './routes.js';

/* ------------------------------------------------------------------ types */

/** The outcome of a single web-push delivery. */
type PushOutcome = 'sent' | 'gone' | 'failed' | 'skipped';

/**
 * The shape of the optional push module.
 *
 * The push module is loaded lazily and structurally, so a missing or an
 * older push module degrades to "no push" instead of taking the API down.
 */
interface PushModule {
  isPushConfigured?: (config: unknown) => boolean;
  configurePush?: (config: unknown) => void;
  deliver?: (
    config: unknown,
    subscription: unknown,
    message: unknown,
  ) => Promise<PushOutcome>;
}

/** The settings this process needs, with a safe default for every value. */
interface ServerSettings {
  host: string;
  port: number;
  logLevel: string;
  nodeEnv: string;
  isProduction: boolean;
  trustProxy: boolean;
  allowedOrigins: string[];
  staticDir: string;
  migrationsDir: string;
  sessionSecret: string;
  /** Only used when the deployment is HTTPS-only. */
  secureCookies: boolean;
  /** Mutating calls per IP per minute; 0 switches the backstop off. */
  writeRateLimit: number;
  dbWaitAttempts: number;
  dbWaitDelayMs: number;
}

export interface BuildServerOptions {
  config?: AppConfig;
  db?: Database;
  clock?: Clock;
}

export interface LumiGreetApp extends FastifyInstance {
  /** The instance itself, so both `app` and `{ app }` styles keep working. */
  app: FastifyInstance;
  db: Database;
  config: AppConfig;
}

/* -------------------------------------------------------------- constants */

const APP_VERSION = '0.1.0';

const API_PREFIX = '/api';

const MUTATING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

/** Assets that are content-hashed by the build and can be cached forever. */
const HASHED_ASSET = /\.[0-9a-f]{8,}\.(js|css|woff2?|png|jpe?g|gif|svg|ico|webp)$/;

/* ---------------------------------------------------------------- helpers */

/**
 * Read one configuration value.
 *
 * `config.ts` validates the environment at boot, but the server keeps a safe
 * default for every key it needs: a missing optional key must never turn
 * into `undefined` inside a template string or a listen call.
 */
function readSetting(config: AppConfig, key: string): unknown {
  return (config as unknown as Record<string, unknown>)[key];
}

function readString(config: AppConfig, key: string, fallback: string): string {
  const value = readSetting(config, key);
  if (typeof value === 'string' && value.trim() !== '') return value.trim();
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return fallback;
}

function readNumber(config: AppConfig, key: string, fallback: number): number {
  const value = readSetting(config, key);
  const parsed = typeof value === 'string' ? Number(value) : value;
  if (typeof parsed === 'number' && Number.isFinite(parsed)) return parsed;
  return fallback;
}

function readBoolean(config: AppConfig, key: string, fallback: boolean): boolean {
  const value = readSetting(config, key);
  if (typeof value === 'boolean') return value;
  if (typeof value === 'string') {
    if (value.toLowerCase() === 'true') return true;
    if (value.toLowerCase() === 'false') return false;
  }
  return fallback;
}

/** Accepts a list or a comma separated string and returns a clean list. */
function readStringList(config: AppConfig, key: string): string[] {
  const value = readSetting(config, key);
  const raw = Array.isArray(value)
    ? value.map((entry) => String(entry))
    : typeof value === 'string'
      ? value.split(',')
      : [];
  return raw.map((entry) => entry.trim().toLowerCase()).filter((entry) => entry !== '');
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve_) => {
    setTimeout(resolve_, ms);
  });
}

/**
 * Ask the database whether it answers.
 *
 * The pool is probed through whichever method the db module exposes, so the
 * readiness endpoint keeps working when the pool grows a new method.
 */
async function probeDatabase(db: Database): Promise<boolean> {
  const candidate = db as unknown as {
    healthy?: () => Promise<boolean> | boolean;
    ping?: () => Promise<unknown> | unknown;
    query?: (sql: string) => Promise<unknown>;
  };
  try {
    if (typeof candidate.healthy === 'function') {
      return (await candidate.healthy.call(db)) === true;
    }
    if (typeof candidate.ping === 'function') {
      await candidate.ping.call(db);
      return true;
    }
    if (typeof candidate.query === 'function') {
      await candidate.query.call(db, 'select 1');
      return true;
    }
  } catch {
    return false;
  }
  return false;
}

/** Close the pool, whatever it is called. */
async function closeDatabase(db: Database, log: FastifyBaseLogger): Promise<void> {
  const candidate = db as unknown as { close?: () => Promise<void> | void };
  if (typeof candidate.close !== 'function') return;
  try {
    await candidate.close.call(db);
  } catch (error) {
    log.error({ err: error }, 'the database pool did not close cleanly');
  }
}

/**
 * A small in-process limiter for the mutating API calls.
 *
 * The routes limit their own sensitive endpoints; this is the coarse
 * backstop for everything else that writes.
 */
function createWriteLimiter(): (
  key: string,
  limit: number,
  windowMs: number,
) => { allowed: boolean; retryAfter: number } {
  const buckets = new Map<string, { count: number; resetAt: number }>();
  return (key, limit, windowMs) => {
    const now = Date.now();
    const bucket = buckets.get(key);
    if (!bucket || bucket.resetAt <= now) {
      buckets.set(key, { count: 1, resetAt: now + windowMs });
      if (buckets.size > 5000) {
        for (const [name, entry] of buckets) {
          if (entry.resetAt <= now) buckets.delete(name);
        }
      }
      return { allowed: true, retryAfter: 0 };
    }
    if (bucket.count >= limit) {
      return {
        allowed: false,
        retryAfter: Math.max(1, Math.ceil((bucket.resetAt - now) / 1000)),
      };
    }
    bucket.count += 1;
    return { allowed: true, retryAfter: 0 };
  };
}

/** Read the settings this process needs out of the validated config. */
function readSettings(config: AppConfig): ServerSettings {
  const nodeEnv = readString(config, 'nodeEnv', readString(config, 'NODE_ENV', 'development'));
  return {
    host: readString(config, 'host', '0.0.0.0'),
    port: readNumber(config, 'port', 8080),
    logLevel: readString(config, 'logLevel', 'info'),
    nodeEnv,
    isProduction: nodeEnv === 'production',
    trustProxy: readBoolean(config, 'trustProxy', true),
    allowedOrigins: readStringList(config, 'allowedOrigins'),
    staticDir: readString(config, 'staticDir', 'frontend/dist'),
    migrationsDir: readString(config, 'migrationsDir', 'backend/migrations'),
    sessionSecret: readString(config, 'sessionSecret', ''),
    secureCookies: readBoolean(config, 'secureCookies', false),
    writeRateLimit: readNumber(config, 'writeRateLimit', 300),
    dbWaitAttempts: readNumber(config, 'dbWaitAttempts', 30),
    dbWaitDelayMs: readNumber(config, 'dbWaitDelayMs', 1000),
  };
}

/**
 * Build the optional push sender.
 *
 * The push module is loaded lazily so that a broken or missing push setup
 * never keeps the API from starting: the in-app prompt stays the only
 * channel in that case.
 */
async function createPushSender(
  config: AppConfig,
  log: FastifyBaseLogger,
): Promise<PushSender | undefined> {
  let push: PushModule | undefined;
  try {
    push = (await import('./push.js')) as unknown as PushModule;
  } catch (error) {
    log.warn({ err: error }, 'the push module is unavailable; push notifications are off');
    return undefined;
  }
  if (!push || typeof push.deliver !== 'function') {
    log.warn('the push module exposes no delivery function; push notifications are off');
    return undefined;
  }
  if (typeof push.isPushConfigured === 'function') {
    let configured = false;
    try {
      configured = push.isPushConfigured(config) === true;
    } catch {
      configured = false;
    }
    if (!configured) {
      log.warn('push is not configured (VAPID keys are missing); the in-app prompt is the only channel');
      return undefined;
    }
  }
  try {
    if (typeof push.configurePush === 'function') push.configurePush(config);
  } catch (error) {
    log.warn({ err: error }, 'push could not be configured; push notifications are off');
    return undefined;
  }

  const deliver = push.deliver;
  const sender: PushSender = {
    isConfigured: () => true,
    deliver: async (
      subscription: { id?: string; endpoint: string; p256dh: string; auth: string },
      message: { title: string; body: string; url?: string; tag?: string },
    ): Promise<PushOutcome> => {
      try {
        const outcome = await deliver(
          config,
          {
            endpoint: subscription.endpoint,
            keys: { p256dh: subscription.p256dh, auth: subscription.auth },
          },
          { title: message.title, body: message.body, url: message.url, tag: message.tag },
        );
        return outcome ?? 'failed';
      } catch (error) {
        log.warn({ err: error }, 'the push delivery failed');
        return 'failed';
      }
    },
  };
  const publicKey = readString(config, 'vapidPublicKey', '');
  if (publicKey !== '') sender.publicKey = publicKey;
  return sender;
}

/* ------------------------------------------------------------- the server */

/**
 * Build the API.
 *
 * The instance is returned directly (so `app.inject()` works in the tests)
 * and it also carries `app`, `db` and `config`, so a caller that destructures
 * the result keeps working.
 */
export async function buildServer(options: BuildServerOptions = {}): Promise<LumiGreetApp> {
  const config = options.config ?? loadConfig();
  const settings = readSettings(config);
  const clock = options.clock ?? systemClock;
  const db = options.db ?? new Database(config);

  const app = Fastify({
    logger: {
      level: settings.logLevel,
      redact: {
        remove: true,
        paths: [
          'req.headers.cookie',
          'req.headers.authorization',
          'req.headers["x-csrf-token"]',
          'res.headers["set-cookie"]',
          'req.body.password',
          'req.body.token',
          'req.body.inviteToken',
          'req.body.invite_token',
          'body.password',
          'body.token',
          'body.inviteToken',
          'body.invite_token',
        ],
      },
    },
    trustProxy: settings.trustProxy,
    bodyLimit: 64 * 1024,
    genReqId: () => randomUUID(),
  }) as LumiGreetApp;

  Object.defineProperties(app, {
    app: { value: app, enumerable: true, configurable: true, writable: true },
    db: { value: db, enumerable: true, configurable: true, writable: true },
    config: { value: config, enumerable: true, configurable: true, writable: true },
  });

  /* --- plugins ------------------------------------------------------- */

  const cookieOptions: Parameters<typeof cookie>[1] = {
    hook: 'onRequest',
    parseOptions: {
      path: '/',
      httpOnly: true,
      sameSite: 'lax',
      secure: settings.secureCookies,
    },
  };
  if (settings.sessionSecret !== '') cookieOptions.secret = settings.sessionSecret;
  app.register(cookie, cookieOptions);

  app.register(helmet, {
    contentSecurityPolicy: {
      useDefaults: true,
      directives: {
        defaultSrc: ["'self'"],
        baseUri: ["'self'"],
        objectSrc: ["'none'"],
        frameAncestors: ["'none'"],
        scriptSrc: ["'self'"],
        styleSrc: ["'self'", "'unsafe-inline'"],
        imgSrc: ["'self'", 'data:', 'blob:'],
        fontSrc: ["'self'", 'data:'],
        connectSrc: ["'self'"],
        manifestSrc: ["'self'"],
        workerSrc: ["'self'", 'blob:'],
        upgradeInsecureRequests: settings.isProduction && settings.secureCookies ? [] : null,
      },
    },
    // The app is served from its own origin; there is nothing to embed.
    crossOriginEmbedderPolicy: false,
    crossOriginResourcePolicy: { policy: 'same-origin' },
    referrerPolicy: { policy: 'strict-origin-when-cross-origin' },
    // HSTS only makes sense when the deployment is HTTPS-only.
    hsts: settings.secureCookies
      ? { maxAge: 15552000, includeSubDomains: true }
      : false,
  });

  /* --- the safety net for the mutating calls -------------------------- */

  const writeLimiter = createWriteLimiter();
  app.addHook('onRequest', async (request, reply) => {
    if (!MUTATING_METHODS.has(request.method)) return;

    const origin = request.headers.origin;
    if (
      origin &&
      settings.allowedOrigins.length > 0 &&
      !settings.allowedOrigins.includes(origin.toLowerCase())
    ) {
      return reply.code(403).send({
        error: { code: 'origin_not_allowed', message: 'This origin may not write to LumiGreet.' },
      });
    }

    if (settings.writeRateLimit > 0) {
      const result = writeLimiter(
        `write:${request.ip}`,
        settings.writeRateLimit,
        60_000,
      );
      if (!result.allowed) {
        reply.header('retry-after', String(result.retryAfter));
        return reply.code(429).send({
          error: {
            code: 'rate_limited',
            message: 'Too many writes. Wait a moment and try again.',
          },
        });
      }
    }
  });

  /* --- health -------------------------------------------------------- */

  app.get('/healthz', async () => ({
    status: 'ok',
    service: 'api',
    version: APP_VERSION,
    uptime: Math.round(process.uptime()),
  }));

  app.get('/readyz', async (_request, reply) => {
    const database = await probeDatabase(db);
    return reply.code(database ? 200 : 503).send({
      status: database ? 'ready' : 'not-ready',
      database: database ? 'up' : 'down',
      version: APP_VERSION,
    });
  });

  app.get('/api/health', async () => ({
    status: 'ok',
    service: 'api',
    version: APP_VERSION,
    uptime: Math.round(process.uptime()),
  }));

  /* --- the API surface ------------------------------------------------ */

  const sender = await createPushSender(config, app.log);
  const deps: RouteDeps = { db, config, clock };
  if (sender) deps.push = sender;
  await registerRoutes(app, deps);

  /* --- the PWA -------------------------------------------------------- */

  const staticRoot = resolve(settings.staticDir);
  const hasStatic = existsSync(staticRoot);
  if (hasStatic) {
    app.register(fastifyStatic, {
      root: staticRoot,
      prefix: '/',
      index: ['index.html'],
      wildcard: true,
      // Never serve the build bookkeeping (.revisions, .versions, dotfiles).
      dotfiles: 'deny',
      // The cache rules below are the only ones.
      cacheControl: false,
      serve: true,
      setHeaders(res, filePath) {
        const name = filePath.toLowerCase();
        if (name.endsWith('.webmanifest')) {
          res.setHeader('content-type', 'application/manifest+json');
          res.setHeader('cache-control', 'no-cache');
          return;
        }
        if (name.endsWith('.svg')) {
          res.setHeader('content-type', 'image/svg+xml');
        }
        if (name.endsWith('.html')) {
          // The shell is read from disk on every request and is never cached,
          // so a revised shell reaches the browser without a rebuild.
          res.setHeader('cache-control', 'no-cache');
          return;
        }
        if (name.endsWith('sw.js')) {
          // The service worker must be able to update itself.
          res.setHeader('cache-control', 'no-cache');
          return;
        }
        if (HASHED_ASSET.test(name)) {
          res.setHeader('cache-control', 'public, max-age=31536000, immutable');
          return;
        }
        res.setHeader('cache-control', 'public, max-age=3600');
      },
    });
  } else {
    app.log.warn(
      { staticDir: staticRoot },
      'the static directory is missing; the web client will not be served',
    );
  }

  /* --- the single page app -------------------------------------------- */

  app.setNotFoundHandler(async (request, reply) => {
    const url = (request.url.split('?')[0] ?? '/').toLowerCase();

    if (url.startsWith(API_PREFIX) || (request.method !== 'GET' && request.method !== 'HEAD')) {
      return reply.code(404).send({
        error: { code: 'not_found', message: 'Nothing lives here.' },
      });
    }

    // A missing asset must not be answered with the HTML shell.
    if (extname(url) !== '') {
      return reply.code(404).send({
        error: { code: 'not_found', message: 'This file does not exist.' },
      });
    }

    if (!hasStatic) {
      return reply.code(503).send({
        error: {
          code: 'frontend_missing',
          message: 'The web client has not been built yet.',
        },
      });
    }

    reply.header('cache-control', 'no-cache');
    return reply.sendFile('index.html');
  });

  return app;
}

/* ---------------------------------------------------------------- the CLI */

async function main(): Promise<void> {
  const config = loadConfig();
  const settings = readSettings(config);
  const app = await buildServer({ config });

  // The one-shot migrate container applies the schema; this is the escape
  // hatch for a plain `node backend/dist/server.js --migrate`.
  if (process.argv.includes('--migrate')) {
    app.log.info('applying the migrations');
    await runMigrations(app.db, settings.migrationsDir);
  }

  // Do not accept traffic before the database answers.
  for (let attempt = 1; attempt <= settings.dbWaitAttempts; attempt += 1) {
    if (await probeDatabase(app.db)) break;
    if (attempt === settings.dbWaitAttempts) {
      app.log.error('the database never became ready; giving up');
      await app.close();
      await closeDatabase(app.db, app.log);
      process.exit(1);
    }
    app.log.warn({ attempt }, 'the database is not ready yet; waiting');
    await sleep(settings.dbWaitDelayMs);
  }

  await app.listen({ port: settings.port, host: settings.host });
  app.log.info(
    {
      host: settings.host,
      port: settings.port,
      env: settings.nodeEnv,
      static: hasStaticDirectory(settings.staticDir),
      version: APP_VERSION,
    },
    'lumigreet api is listening',
  );

  let closing = false;
  const shutdown = async (signal: string): Promise<void> => {
    if (closing) return;
    closing = true;
    app.log.info({ signal }, 'shutting down');
    const guard = setTimeout(() => {
      app.log.error('the shutdown took too long; leaving');
      process.exit(1);
    }, 10_000);
    guard.unref();
    try {
      await app.close();
      await closeDatabase(app.db, app.log);
    } catch (error) {
      app.log.error({ err: error }, 'the shutdown failed');
    }
    clearTimeout(guard);
    process.exit(0);
  };

  process.on('SIGTERM', () => {
    void shutdown('SIGTERM');
  });
  process.on('SIGINT', () => {
    void shutdown('SIGINT');
  });
}

function hasStaticDirectory(staticDir: string): boolean {
  return existsSync(resolve(staticDir));
}

const invokedDirectly =
  typeof process.argv[1] === 'string' &&
  import.meta.url === pathToFileURL(process.argv[1]).href;

if (invokedDirectly) {
  await main();
}
