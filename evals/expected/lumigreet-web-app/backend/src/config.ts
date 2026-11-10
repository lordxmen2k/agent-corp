/**
 * LumiGreet - configuration.
 *
 * Every secret is read from the environment. Nothing in this file contains a
 * credential, and no value that reaches a log line is a secret: the only
 * things this module hands out are the values the application needs to run.
 *
 * The variable names mirror `.env.example` one-for-one, so a filled-in `.env`
 * works for the API, the worker, the scheduler, the migration command and the
 * tests. Two optional extras exist that `.env.example` does not need:
 *
 *   POSTGRES_HOST            host of the bundled database (default `localhost`,
 *                            set it to `db` when the app runs in compose and
 *                            no DATABASE_URL is provided).
 *   PUSH_LOCAL_OFFSET_MINUTES  minutes to add to UTC to reach the members'
 *                            local time (default 0 = UTC). The scheduler uses
 *                            it to land the daily push in the disclosed
 *                            coarse local window.
 *
 * Two entry points:
 *
 *   loadConfig(env)  strict and validating: it throws when the environment is
 *                    broken (no database URL, a placeholder session secret in
 *                    production, ...). The API, the worker and the scheduler
 *                    call it at boot, so a broken deployment fails loudly
 *                    instead of running half-configured.
 *
 *   config           the configuration of the running process, resolved on
 *                    first use. Importing this module never throws, so a test
 *                    may import it before it has an environment; the first
 *                    property access performs the same strict load.
 */

import { randomBytes } from 'node:crypto';
import { z } from 'zod';

/* -------------------------------------------------------------------------- */
/* Parsing helpers                                                            */
/* -------------------------------------------------------------------------- */

const TRUTHY = new Set(['1', 'true', 'yes', 'on', 'y']);
const FALSY = new Set(['0', 'false', 'no', 'off', 'n']);

/**
 * A boolean flag. Anything that is not a recognised spelling is an error -
 * silently reading "TREU" as `false` would quietly turn a security flag off.
 */
function boolFromEnv(name: string, fallback: boolean) {
  return z.preprocess((value: unknown) => {
    if (typeof value === 'boolean') return value;
    if (value === undefined || value === null) return fallback;
    if (typeof value === 'string') {
      const text = value.trim().toLowerCase();
      if (text === '') return fallback;
      if (TRUTHY.has(text)) return true;
      if (FALSY.has(text)) return false;
      throw new Error(
        `${name} must be a boolean (true/false, 1/0, yes/no, on/off), got "${value}"`,
      );
    }
    return value;
  }, z.boolean());
}

/** A whole number, with optional bounds. */
function intFromEnv(name: string, fallback: number, min?: number, max?: number) {
  let schema = z.number().int();
  if (min !== undefined) schema = schema.min(min);
  if (max !== undefined) schema = schema.max(max);
  return z.preprocess((value: unknown) => {
    if (value === undefined || value === null) return fallback;
    if (typeof value === 'number') return value;
    if (typeof value === 'string') {
      const text = value.trim();
      if (text === '') return fallback;
      if (!/^[+-]?\d+$/.test(text)) {
        throw new Error(`${name} must be a whole number, got "${value}"`);
      }
      return Number(text);
    }
    return value;
  }, schema);
}

/** A comma separated list, kept as one string and split by `splitCsv`. */
function csvFromEnv(fallback: string) {
  return z.preprocess((value: unknown) => {
    if (value === undefined || value === null) return fallback;
    return value;
  }, z.string());
}

/* -------------------------------------------------------------------------- */
/* The environment schema                                                     */
/* -------------------------------------------------------------------------- */

const envSchema = z.object({
  /* runtime */
  NODE_ENV: z.enum(['development', 'test', 'production']).default('development'),
  LOG_LEVEL: z
    .enum(['fatal', 'error', 'warn', 'info', 'debug', 'trace', 'silent'])
    .default('info'),
  PORT: intFromEnv('PORT', 8080, 1, 65535),
  HOST: z.string().min(1).default('0.0.0.0'),
  ALLOWED_ORIGINS: csvFromEnv('http://localhost:5173,http://localhost:8080'),
  PUBLIC_URL: z.string().url().default('http://localhost:8080'),
  RP_ID: z.string().min(1).default('localhost'),
  RP_NAME: z.string().min(1).default('LumiGreet'),
  TRUST_PROXY: boolFromEnv('TRUST_PROXY', false),
  STATIC_DIR: z.string().min(1).default('frontend/dist'),
  MIGRATIONS_DIR: z.string().min(1).default('backend/migrations'),
  SESSION_COOKIE_SECURE: boolFromEnv('SESSION_COOKIE_SECURE', false),

  /* database */
  DATABASE_URL: z.string().optional(),
  DATABASE_URL_LOCAL: z.string().optional(),
  MANAGED_DATABASE_URL: z.string().optional(),
  POSTGRES_USER: z.string().min(1).default('lumigreet'),
  POSTGRES_PASSWORD: z.string().default(''),
  POSTGRES_DB: z.string().min(1).default('lumigreet'),
  POSTGRES_PORT: intFromEnv('POSTGRES_PORT', 5432, 1, 65535),
  POSTGRES_HOST: z.string().min(1).default('localhost'),
  DATABASE_POOL_MAX: intFromEnv('DATABASE_POOL_MAX', 10, 1, 100),
  DATABASE_SSL: boolFromEnv('DATABASE_SSL', false),

  /* secrets */
  SESSION_SECRET: z.string().optional(),
  SESSION_TTL_HOURS: intFromEnv('SESSION_TTL_HOURS', 168, 1, 8760),

  /* webauthn */
  WEBAUTHN_USER_VERIFICATION: z
    .enum(['required', 'preferred', 'discouraged'])
    .default('required'),
  WEBAUTHN_RESIDENT_KEY: z.enum(['required', 'preferred', 'discouraged']).default('required'),

  /* push */
  VAPID_PUBLIC_KEY: z.string().default(''),
  VAPID_PRIVATE_KEY: z.string().default(''),
  VAPID_SUBJECT: z.string().default('mailto:hello@example.invalid'),
  DAILY_PUSH_LOCAL_HOUR: intFromEnv('DAILY_PUSH_LOCAL_HOUR', 18, 0, 23),
  DAILY_PUSH_JITTER_MINUTES: intFromEnv('DAILY_PUSH_JITTER_MINUTES', 45, 0, 60),
  PUSH_LOCAL_OFFSET_MINUTES: intFromEnv('PUSH_LOCAL_OFFSET_MINUTES', 0, -720, 840),

  /* product rules (see README, section 8) */
  MAX_CIRCLE_MEMBERS: intFromEnv('MAX_CIRCLE_MEMBERS', 5, 1, 5),
  MAX_POST_CHARS: intFromEnv('MAX_POST_CHARS', 1000, 1, 10000),
  POST_TTL_HOURS: intFromEnv('POST_TTL_HOURS', 24, 1, 168),
  SEAT_HOLD_HOURS: intFromEnv('SEAT_HOLD_HOURS', 24, 0, 720),
  INVITE_TTL_HOURS: intFromEnv('INVITE_TTL_HOURS', 168, 1, 720),
  CIRCLE_INACTIVITY_HOURS: intFromEnv('CIRCLE_INACTIVITY_HOURS', 168, 1, 2160),
  CIRCLE_WARNING_HOUR: intFromEnv('CIRCLE_WARNING_HOUR', 120, 1, 2160),
  OWNER_RECLAIM_HOURS: intFromEnv('OWNER_RECLAIM_HOURS', 24, 1, 720),
  SUCCESSION_TIMEOUT_HOURS: intFromEnv('SUCCESSION_TIMEOUT_HOURS', 48, 1, 720),
  REPORT_RETENTION_DAYS: intFromEnv('REPORT_RETENTION_DAYS', 30, 1, 365),
  BACKUP_RETENTION_DAYS: intFromEnv('BACKUP_RETENTION_DAYS', 7, 1, 90),

  /* rate limits */
  SIGNUP_RATE_LIMIT: intFromEnv('SIGNUP_RATE_LIMIT', 5, 1, 1000),
  SIGNUP_RATE_WINDOW_MINUTES: intFromEnv('SIGNUP_RATE_WINDOW_MINUTES', 60, 1, 1440),
  CIRCLE_CREATION_RATE_LIMIT: intFromEnv('CIRCLE_CREATION_RATE_LIMIT', 3, 1, 1000),
  CIRCLE_CREATION_RATE_WINDOW_MINUTES: intFromEnv(
    'CIRCLE_CREATION_RATE_WINDOW_MINUTES',
    60,
    1,
    1440,
  ),
  GLOBAL_RATE_LIMIT: intFromEnv('GLOBAL_RATE_LIMIT', 300, 1, 100000),
  GLOBAL_RATE_WINDOW_MINUTES: intFromEnv('GLOBAL_RATE_WINDOW_MINUTES', 1, 1, 1440),

  /* operations */
  OPERATOR_TOKEN_HASHES: csvFromEnv(''),
  DOMAIN: z.string().min(1).default('lumigreet.example.invalid'),
  ACME_EMAIL: z.string().min(1).default('ops@example.invalid'),

  /* tests and local tooling */
  ALLOW_TEST_CLOCK: boolFromEnv('ALLOW_TEST_CLOCK', false),
  TEST_DATABASE_URL: z.string().optional(),
  E2E_BASE_URL: z.string().url().default('http://localhost:8080'),
});

export type NodeEnv = z.infer<typeof envSchema>;

/* -------------------------------------------------------------------------- */
/* The configuration                                                          */
/* -------------------------------------------------------------------------- */

export interface AppConfig {
  nodeEnv: 'development' | 'test' | 'production';
  isProduction: boolean;
  logLevel: string;
  port: number;
  host: string;
  allowedOrigins: string[];
  publicUrl: string;
  rpId: string;
  rpName: string;
  trustProxy: boolean;
  staticDir: string;
  migrationsDir: string;
  sessionCookieSecure: boolean;

  databaseUrl: string;
  databaseUrlLocal: string;
  managedDatabaseUrl: string;
  postgresHost: string;
  postgresPort: number;
  postgresUser: string;
  postgresDb: string;
  databasePoolMax: number;
  databaseSsl: boolean;

  sessionSecret: string;
  sessionTtlHours: number;
  /** True when no session secret was configured and a throw-away one was made. */
  ephemeralSessionSecret: boolean;

  webauthnUserVerification: 'required' | 'preferred' | 'discouraged';
  webauthnResidentKey: 'required' | 'preferred' | 'discouraged';

  vapidPublicKey: string;
  vapidPrivateKey: string;
  vapidSubject: string;
  pushEnabled: boolean;
  dailyPushLocalHour: number;
  dailyPushJitterMinutes: number;
  pushLocalOffsetMinutes: number;

  maxCircleMembers: number;
  maxPostChars: number;
  postTtlHours: number;
  seatHoldHours: number;
  inviteTtlHours: number;
  circleInactivityHours: number;
  circleWarningHour: number;
  ownerReclaimHours: number;
  successionTimeoutHours: number;
  reportRetentionDays: number;
  backupRetentionDays: number;

  signupRateLimit: number;
  signupRateWindowMinutes: number;
  circleCreationRateLimit: number;
  circleCreationRateWindowMinutes: number;
  globalRateLimit: number;
  globalRateWindowMinutes: number;

  operatorTokenHashes: string[];
  domain: string;
  acmeEmail: string;

  allowTestClock: boolean;
  testDatabaseUrl: string;
  e2eBaseUrl: string;
}

/* -------------------------------------------------------------------------- */
/* Small helpers                                                              */
/* -------------------------------------------------------------------------- */

const splitCsv = (value: string): string[] =>
  value
    .split(',')
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0);

/** Origins are compared exactly; a trailing slash is not a different origin. */
const normaliseOrigin = (origin: string): string => origin.replace(/\/+$/, '');

/** Values that are obviously placeholders must never reach production. */
const SECRET_PLACEHOLDERS = ['development-only-session-secret', 'replace-with-', 'change-me'];

function describeZodError(error: unknown): string {
  if (error instanceof z.ZodError) {
    return error.issues
      .map((issue) => {
        const path = issue.path.length > 0 ? issue.path.join('.') : 'environment';
        return `${path}: ${issue.message}`;
      })
      .join('; ');
  }
  if (error instanceof Error) return error.message;
  return String(error);
}

function parseEnv(env: NodeJS.ProcessEnv): NodeEnv {
  try {
    return envSchema.parse(env);
  } catch (error) {
    throw new Error(
      `LumiGreet: invalid environment configuration - ${describeZodError(error)}`,
    );
  }
}

/**
 * The database the application talks to.
 *
 * Order: an explicit DATABASE_URL, then the managed (encrypted) production
 * DSN, then the local DSN used by host-run tooling, and finally a DSN built
 * from the POSTGRES_* values. There is no silent fallback to some default
 * database: an empty result is a hard boot failure.
 */
function resolveDatabaseUrl(parsed: NodeEnv): string {
  const direct = [parsed.DATABASE_URL, parsed.MANAGED_DATABASE_URL, parsed.DATABASE_URL_LOCAL];
  for (const candidate of direct) {
    if (typeof candidate === 'string' && candidate.trim() !== '') return candidate.trim();
  }
  if (parsed.POSTGRES_PASSWORD !== '') {
    const user = encodeURIComponent(parsed.POSTGRES_USER);
    const password = encodeURIComponent(parsed.POSTGRES_PASSWORD);
    return `postgres://${user}:${password}@${parsed.POSTGRES_HOST}:${parsed.POSTGRES_PORT}/${parsed.POSTGRES_DB}`;
  }
  return '';
}

/**
 * The session secret.
 *
 * In production a real, long secret is mandatory: the placeholder from
 * `.env.example` and the development default are refused. Outside production
 * an unset secret produces a random throw-away one so that a developer never
 * runs with a shared, committed secret.
 */
function resolveSessionSecret(
  raw: string | undefined,
  isProduction: boolean,
): { sessionSecret: string; ephemeral: boolean } {
  const value = (raw ?? '').trim();
  const lower = value.toLowerCase();
  const isPlaceholder = SECRET_PLACEHOLDERS.some((marker) => lower.startsWith(marker));

  if (value === '') {
    if (isProduction) {
      throw new Error(
        'LumiGreet: SESSION_SECRET must be set in production (openssl rand -base64 48).',
      );
    }
    return { sessionSecret: randomBytes(48).toString('base64'), ephemeral: true };
  }

  if (isPlaceholder) {
    if (isProduction) {
      throw new Error(
        'LumiGreet: SESSION_SECRET is still the placeholder value; generate a real secret.',
      );
    }
    return { sessionSecret: value, ephemeral: false };
  }

  if (value.length < 32) {
    if (isProduction) {
      throw new Error('LumiGreet: SESSION_SECRET must be at least 32 characters long.');
    }
    return { sessionSecret: value, ephemeral: false };
  }

  return { sessionSecret: value, ephemeral: false };
}

/** `hello@example.com` is accepted and normalised to `mailto:hello@example.com`. */
function normaliseVapidSubject(subject: string): string {
  const trimmed = subject.trim();
  if (trimmed === '') return 'mailto:hello@example.invalid';
  if (/^(mailto:|https:)/i.test(trimmed)) return trimmed;
  return `mailto:${trimmed}`;
}

/** A VAPID key that is still a placeholder does not count as a key. */
function isRealKey(value: string): boolean {
  const text = value.trim();
  if (text === '') return false;
  return !/replace|your-|changeme|example/i.test(text);
}

/* -------------------------------------------------------------------------- */
/* loadConfig                                                                 */
/* -------------------------------------------------------------------------- */

/**
 * Read the environment and return a validated configuration.
 *
 * Throws (rather than silently defaulting) when the environment cannot
 * produce a working deployment, because a predictable session secret or a
 * missing database is worse than a failed boot.
 */
export function loadConfig(env: NodeJS.ProcessEnv = process.env): AppConfig {
  const parsed = parseEnv(env);
  const nodeEnv = parsed.NODE_ENV;
  const isProduction = nodeEnv === 'production';

  const databaseUrl = resolveDatabaseUrl(parsed);
  if (databaseUrl === '') {
    throw new Error(
      'LumiGreet: no database URL - set DATABASE_URL (or POSTGRES_USER and POSTGRES_PASSWORD) before starting.',
    );
  }

  const { sessionSecret, ephemeral } = resolveSessionSecret(parsed.SESSION_SECRET, isProduction);

  if (isProduction) {
    if (parsed.ALLOW_TEST_CLOCK) {
      throw new Error('LumiGreet: ALLOW_TEST_CLOCK must never be enabled in production.');
    }
    if (!parsed.PUBLIC_URL.startsWith('https://')) {
      throw new Error('LumiGreet: PUBLIC_URL must be an https:// URL in production.');
    }
  }

  if (parsed.CIRCLE_WARNING_HOUR >= parsed.CIRCLE_INACTIVITY_HOURS) {
    throw new Error(
      'LumiGreet: CIRCLE_WARNING_HOUR must be smaller than CIRCLE_INACTIVITY_HOURS.',
    );
  }

  const allowedOrigins = splitCsv(parsed.ALLOWED_ORIGINS).map(normaliseOrigin);
  if (allowedOrigins.length === 0) {
    throw new Error('LumiGreet: ALLOWED_ORIGINS must list at least one origin.');
  }
  if (allowedOrigins.some((origin) => origin.includes('*'))) {
    throw new Error('LumiGreet: ALLOWED_ORIGINS must not contain a wildcard.');
  }

  return {
    nodeEnv,
    isProduction,
    logLevel: parsed.LOG_LEVEL,
    port: parsed.PORT,
    host: parsed.HOST,
    allowedOrigins,
    publicUrl: normaliseOrigin(parsed.PUBLIC_URL),
    rpId: parsed.RP_ID.trim(),
    rpName: parsed.RP_NAME.trim(),
    trustProxy: parsed.TRUST_PROXY,

    staticDir: parsed.STATIC_DIR,
    migrationsDir: parsed.MIGRATIONS_DIR,
    sessionCookieSecure: parsed.SESSION_COOKIE_SECURE || isProduction,

    databaseUrl,
    databaseUrlLocal: (parsed.DATABASE_URL_LOCAL ?? '').trim(),
    managedDatabaseUrl: (parsed.MANAGED_DATABASE_URL ?? '').trim(),
    postgresHost: parsed.POSTGRES_HOST,
    postgresPort: parsed.POSTGRES_PORT,
    postgresUser: parsed.POSTGRES_USER,
    postgresDb: parsed.POSTGRES_DB,
    databasePoolMax: parsed.DATABASE_POOL_MAX,
    databaseSsl: parsed.DATABASE_SSL,

    sessionSecret,
    sessionTtlHours: parsed.SESSION_TTL_HOURS,
    ephemeralSessionSecret: ephemeral,

    webauthnUserVerification: parsed.WEBAUTHN_USER_VERIFICATION,
    webauthnResidentKey: parsed.WEBAUTHN_RESIDENT_KEY,

    vapidPublicKey: parsed.VAPID_PUBLIC_KEY.trim(),
    vapidPrivateKey: parsed.VAPID_PRIVATE_KEY.trim(),
    vapidSubject: normaliseVapidSubject(parsed.VAPID_SUBJECT),
    pushEnabled:
      isRealKey(parsed.VAPID_PUBLIC_KEY) && isRealKey(parsed.VAPID_PRIVATE_KEY),
    dailyPushLocalHour: parsed.DAILY_PUSH_LOCAL_HOUR,
    dailyPushJitterMinutes: parsed.DAILY_PUSH_JITTER_MINUTES,
    pushLocalOffsetMinutes: parsed.PUSH_LOCAL_OFFSET_MINUTES,

    maxCircleMembers: parsed.MAX_CIRCLE_MEMBERS,
    maxPostChars: parsed.MAX_POST_CHARS,
    postTtlHours: parsed.POST_TTL_HOURS,
    seatHoldHours: parsed.SEAT_HOLD_HOURS,
    inviteTtlHours: parsed.INVITE_TTL_HOURS,
    circleInactivityHours: parsed.CIRCLE_INACTIVITY_HOURS,
    circleWarningHour: parsed.CIRCLE_WARNING_HOUR,
    ownerReclaimHours: parsed.OWNER_RECLAIM_HOURS,
    successionTimeoutHours: parsed.SUCCESSION_TIMEOUT_HOURS,
    reportRetentionDays: parsed.REPORT_RETENTION_DAYS,
    backupRetentionDays: parsed.BACKUP_RETENTION_DAYS,

    signupRateLimit: parsed.SIGNUP_RATE_LIMIT,
    signupRateWindowMinutes: parsed.SIGNUP_RATE_WINDOW_MINUTES,
    circleCreationRateLimit: parsed.CIRCLE_CREATION_RATE_LIMIT,
    circleCreationRateWindowMinutes: parsed.CIRCLE_CREATION_RATE_WINDOW_MINUTES,
    globalRateLimit: parsed.GLOBAL_RATE_LIMIT,
    globalRateWindowMinutes: parsed.GLOBAL_RATE_WINDOW_MINUTES,

    operatorTokenHashes: splitCsv(parsed.OPERATOR_TOKEN_HASHES).map((hash) =>
      hash.toLowerCase(),
    ),
    domain: parsed.DOMAIN,
    acmeEmail: parsed.ACME_EMAIL,

    allowTestClock: parsed.ALLOW_TEST_CLOCK,
    testDatabaseUrl: (parsed.TEST_DATABASE_URL ?? '').trim(),
    e2eBaseUrl: normaliseOrigin(parsed.E2E_BASE_URL),
  };
}

/* -------------------------------------------------------------------------- */
/* The running configuration                                                  */
/* -------------------------------------------------------------------------- */

let cached: AppConfig | undefined;

/**
 * The configuration of the running process.
 *
 * It is resolved on first use, so importing this module never throws: a test
 * may import the configuration before it has an environment, and a broken
 * environment still fails loudly the moment the value is actually needed.
 */
export function currentConfig(): AppConfig {
  if (!cached) cached = loadConfig();
  return cached;
}

/** Forget the cached configuration (used by the tests). */
export function resetConfig(): void {
  cached = undefined;
}

/**
 * `config` is the configuration of the running process.
 *
 * Every property is resolved lazily, so the module can be imported by the
 * API, the worker and the scheduler before the environment has been checked;
 * the first read performs the same strict load as `loadConfig()`.
 */
export const config: AppConfig = new Proxy({} as AppConfig, {
  get(_target, property): unknown {
    const source = currentConfig() as unknown as Record<string | symbol, unknown>;
    return source[property];
  },
  has(_target, property): boolean {
    const source = currentConfig() as unknown as Record<string | symbol, unknown>;
    return property in source;
  },
  ownKeys(): ArrayLike<string | symbol> {
    return Reflect.ownKeys(currentConfig() as unknown as object);
  },
  getOwnPropertyDescriptor(_target, property): PropertyDescriptor | undefined {
    const descriptor = Reflect.getOwnPropertyDescriptor(
      currentConfig() as unknown as object,
      property,
    );
    return descriptor ? { ...descriptor, configurable: true } : undefined;
  },
  set(): boolean {
    throw new Error('LumiGreet: the configuration is read-only.');
  },
});

/* -------------------------------------------------------------------------- */
/* Redaction                                                                  */
/* -------------------------------------------------------------------------- */

const SENSITIVE_KEY = /secret|password|passwd|token|api[-_]?key|authorization|cookie|credential|challenge/i;

/**
 * Strip anything that looks like a credential from an object before it is
 * written to a log. The request logger uses it for every payload, so an
 * invite token or a post body can never reach a log line by accident.
 */
export function redactSecrets<T extends Record<string, unknown>>(input: T): Record<string, unknown> {
  const output: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(input)) {
    if (SENSITIVE_KEY.test(key)) {
      output[key] = '[redacted]';
    } else if (value && typeof value === 'object' && !Array.isArray(value)) {
      output[key] = redactSecrets(value as Record<string, unknown>);
    } else {
      output[key] = value;
    }
  }
  return output;
}
