/**
 * LumiGreet - the HTTP surface.
 *
 * Every route lives in this file. The rules live in `domain.ts`, the database
 * in `db.ts`, the configuration in `config.ts` and the push delivery in
 * `push.ts`; this file is the thin layer that turns an HTTP request into
 * those calls and their result back into an HTTP response.
 *
 * Security rules this file keeps:
 *   * a session cookie is a random 128-bit token; only its SHA-256 hash is
 *     stored, so a database leak does not hand out sessions;
 *   * every state-changing request from a browser must carry the session's
 *     CSRF secret in `x-csrf-token` and must come from an allowed origin;
 *   * invite tokens are generated here, shown exactly once and stored only as
 *     a hash;
 *   * post bodies and invite tokens are never written to a log line.
 */

import type { FastifyInstance, FastifyReply, FastifyRequest } from 'fastify';
import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';
import type { AppConfig } from './config.js';
import type { Database } from './db.js';
import {
  FEED_END_LINE,
  type Clock,
  canRejoin,
  generateInviteToken,
  hashInviteToken,
  inviteExpiresAt,
  postExpiresAt,
  seatHeldUntil,
  validateUsername,
  visiblePosts,
} from './domain.js';

/* ------------------------------------------------------------------ types */

/** The version of the terms a new account accepts. */
export const TERMS_VERSION = '2025-01-01';

const SESSION_COOKIE = 'lg_session';
const CSRF_HEADER = 'x-csrf-token';
const FEED_LIMIT = 50;

/** Everything the routes need from the outside world. */
export interface RouteDeps {
  db: Database;
  config: AppConfig;
  clock: Clock;
  /** Optional push sender; when absent the in-app prompt is the only channel. */
  push?: PushSender;
}

/** The slice of `push.ts` the routes use. */
export interface PushSender {
  isConfigured?: () => boolean;
  deliver?: (
    subscription: { id?: string; endpoint: string; p256dh: string; auth: string },
    message: { title: string; body: string; url?: string; tag?: string },
  ) => Promise<'sent' | 'gone' | 'failed' | 'skipped'>;
  publicKey?: string;
}

interface UserRow {
  id: string;
  username: string;
  username_lower: string;
  terms_version: string;
  confirmed_adult_at: Date;
  is_test: boolean;
  created_at: Date;
}

interface SessionRow {
  id: string;
  user_id: string;
  csrf_secret: string;
  expires_at: Date;
  revoked_at: Date | null;
}

interface CircleRow {
  id: string;
  name: string;
  owner_user_id: string | null;
  status: 'active' | 'succession' | 'dissolving' | 'closed';
  max_members: number;
  created_at: Date;
  last_activity_at: Date;
  dissolution_warning_at: Date | null;
  closed_at: Date | null;
}

interface MembershipRow {
  id: string;
  circle_id: string;
  user_id: string;
  role: 'owner' | 'member';
  status: 'active' | 'left' | 'removed';
  seat_status: 'occupied' | 'held' | 'open';
  joined_at: Date;
  left_at: Date | null;
  removed_at: Date | null;
  seat_held_until: Date | null;
}

/* ------------------------------------------------------------- primitives */

/** A parsed JSON body that is never `undefined`. */
function body(request: FastifyRequest): Record<string, unknown> {
  const raw = (request as { body?: unknown }).body;
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    return raw as Record<string, unknown>;
  }
  return {};
}

function str(value: unknown): string | null {
  return typeof value === 'string' ? value : null;
}

function num(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function fail(
  reply: FastifyReply,
  status: number,
  code: string,
  message: string,
  field?: string,
): FastifyReply {
  return reply
    .code(status)
    .send({ error: { code, message, ...(field ? { field } : {}) } });
}

/** Parse the `Cookie` header without depending on a cookie plugin. */
export function parseCookies(header: string | undefined): Record<string, string> {
  const jar: Record<string, string> = {};
  if (!header) return jar;
  for (const part of header.split(';')) {
    const index = part.indexOf('=');
    if (index < 0) continue;
    const name = part.slice(0, index).trim();
    if (!name) continue;
    const value = part.slice(index + 1).trim();
    try {
      jar[name] = decodeURIComponent(value);
    } catch {
      jar[name] = value;
    }
  }
  return jar;
}

/** Constant-time comparison of two strings of any length. */
function safeEqual(a: string, b: string): boolean {
  const left = Buffer.from(a, 'utf8');
  const right = Buffer.from(b, 'utf8');
  if (left.length !== right.length) return false;
  return timingSafeEqual(left, right);
}

function sha256Hex(value: string): string {
  return createHash('sha256').update(value, 'utf8').digest('hex');
}

function base64url(buffer: Buffer): string {
  return buffer.toString('base64url');
}

function uuidToBase64url(uuid: string): string {
  return uuid.replace(/-/g, '');
}

/* ------------------------------------------------------------ rate limiting */

interface RateRule {
  limit: number;
  windowMs: number;
}

const rateBuckets = new Map<string, number[]>();

/**
 * A small in-process rate limiter: enough for a single-node MVP and honest
 * about its limits. Every rule is keyed by user id when we know one and by
 * client address otherwise.
 */
export function hitRateLimit(key: string, rule: RateRule): { allowed: boolean; retryAfter: number } {
  const now = Date.now();
  const hits = (rateBuckets.get(key) ?? []).filter((at) => now - at < rule.windowMs);
  if (hits.length >= rule.limit) {
    rateBuckets.set(key, hits);
    const retryAfter = Math.max(1, Math.ceil((rule.windowMs - (now - hits[0])) / 1000));
    return { allowed: false, retryAfter };
  }
  hits.push(now);
  rateBuckets.set(key, hits);
  if (rateBuckets.size > 5000) {
    for (const [bucketKey, values] of rateBuckets) {
      if (values.every((at) => now - at >= rule.windowMs)) rateBuckets.delete(bucketKey);
    }
  }
  return { allowed: true, retryAfter: 0 };
}

/** The address of the client, honouring `trust-proxy` when it is enabled. */
function clientAddress(request: FastifyRequest, config: AppConfig): string {
  if (config.trustProxy) {
    const forwarded = request.headers['x-forwarded-for'];
    const first = Array.isArray(forwarded) ? forwarded[0] : forwarded;
    if (first) return first.split(',')[0].trim();
  }
  return request.ip ?? 'unknown';
}

/* ---------------------------------------------------------------- sessions */

interface AuthContext {
  user: UserRow;
  session: SessionRow;
}

/** Load the session of a request, if it has a live one. */
async function loadSession(
  request: FastifyRequest,
  deps: RouteDeps,
): Promise<AuthContext | null> {
  const jar = parseCookies(request.headers.cookie);
  const token = jar[SESSION_COOKIE];
  if (!token) return null;

  const rows = await deps.db.query<SessionRow & UserRow>(
    `SELECT s.id            AS id,
            s.user_id       AS user_id,
            s.csrf_secret   AS csrf_secret,
            s.expires_at    AS expires_at,
            s.revoked_at    AS revoked_at,
            u.id            AS uid,
            u.username      AS username,
            u.username_lower AS username_lower,
            u.terms_version AS terms_version,
            u.confirmed_adult_at AS confirmed_adult_at,
            u.is_test       AS is_test,
            u.created_at    AS created_at
       FROM sessions s
       JOIN users u ON u.id = s.user_id
      WHERE s.token_hash = $1`,
    [Buffer.from(sha256Hex(token), 'hex')],
  );

  const row = rows[0];
  if (!row) return null;

  const now = deps.clock.now();
  if (row.revoked_at) return null;
  if (row.expires_at.getTime() <= now.getTime()) return null;

  const user: UserRow = {
    id: row.user_id,
    username: row.username,
    username_lower: row.username_lower,
    terms_version: row.terms_version,
    confirmed_adult_at: row.confirmed_adult_at,
    is_test: row.is_test,
    created_at: row.created_at,
  };

  return { user, session: row };
}

function setSessionCookie(
  reply: FastifyReply,
  token: string,
  config: AppConfig,
  ttlHours: number,
): void {
  const parts = [
    `${SESSION_COOKIE}=${encodeURIComponent(token)}`,
    'Path=/',
    'HttpOnly',
    'SameSite=Lax',
    `Max-Age=${Math.max(1, Math.round(ttlHours * 60 * 60))}`,
  ];
  if (config.sessionCookieSecure) parts.push('Secure');
  reply.header('set-cookie', parts.join('; '));
}

function clearSessionCookie(reply: FastifyReply, config: AppConfig): void {
  const parts = [
    `${SESSION_COOKIE}=`,
    'Path=/',
    'HttpOnly',
    'SameSite=Lax',
    'Max-Age=0',
  ];
  if (config.sessionCookieSecure) parts.push('Secure');
  reply.header('set-cookie', parts.join('; '));
}

/** Create a session row and hand the raw cookie value back to the caller. */
async function createSession(
  deps: RouteDeps,
  userId: string,
  userAgent: string | null,
): Promise<{ token: string; csrfSecret: string }> {
  const token = base64url(randomBytes(32));
  const csrfSecret = base64url(randomBytes(24));
  const now = deps.clock.now();
  const expiresAt = new Date(now.getTime() + deps.config.sessionTtlHours * 60 * 60 * 1000);

  await deps.db.query(
    `INSERT INTO sessions (user_id, token_hash, csrf_secret, user_agent, created_at, expires_at, last_seen_at)
     VALUES ($1, $2, $3, $4, $5, $6, $5)`,
    [
      userId,
      Buffer.from(sha256Hex(token), 'hex'),
      csrfSecret,
      userAgent,
      now,
      expiresAt,
    ],
  );

  return { token, csrfSecret };
}

/* -------------------------------------------------------------- webauthn */

interface PendingChallenge {
  challenge: string;
  kind: 'registration' | 'authentication';
  username?: string;
  expiresAt: number;
}

/**
 * WebAuthn ceremonies are bound to a challenge that must not be reusable.
 * The challenges live in memory for the length of one ceremony; a restart
 * simply asks the browser to start over.
 */
const pendingChallenges = new Map<string, PendingChallenge>();

function rememberChallenge(
  key: string,
  challenge: PendingChallenge,
  deps: RouteDeps,
): void {
  const now = deps.clock.now().getTime();
  for (const [existingKey, existing] of pendingChallenges) {
    if (existing.expiresAt <= now) pendingChallenges.delete(existingKey);
  }
  pendingChallenges.set(key, challenge);
}

function takeChallenge(key: string, deps: RouteDeps): PendingChallenge | null {
  const found = pendingChallenges.get(key) ?? null;
  pendingChallenges.delete(key);
  if (!found) return null;
  if (found.expiresAt <= deps.clock.now().getTime()) return null;
  return found;
}

/**
 * The WebAuthn library is loaded lazily so that the API still boots (and the
 * rest of the product still works) when the key material is not configured.
 */
interface WebauthnModule {
  generateRegistrationOptions: (options: unknown) => Promise<Record<string, unknown>>;
  verifyRegistrationResponse: (options: unknown) => Promise<Record<string, unknown>>;
  generateAuthenticationOptions: (options: unknown) => Promise<Record<string, unknown>>;
  verifyAuthenticationResponse: (options: unknown) => Promise<Record<string, unknown>>;
}

let webauthnCache: WebauthnModule | null | undefined;

async function loadWebauthn(): Promise<WebauthnModule | null> {
  if (webauthnCache !== undefined) return webauthnCache;
  try {
    const specifier = '@simplewebauthn/server';
    const loaded = (await import(specifier)) as unknown as WebauthnModule;
    webauthnCache = loaded;
  } catch {
    webauthnCache = null;
  }
  return webauthnCache;
}

/* ----------------------------------------------------------------- router */

export interface RegisterOptions {
  app: FastifyInstance;
  deps: RouteDeps;
}

/**
 * Attach every route to the Fastify application.
 *
 * The function returns the application so that it can be chained:
 * `registerRoutes(app, deps).listen(...)`.
 */
export function registerRoutes(app: FastifyInstance, deps: RouteDeps): FastifyInstance {
  const { db, config, clock } = deps;

  /** Reject a request that does not come from an allowed origin. */
  function originAllowed(request: FastifyRequest): boolean {
    const origin = request.headers.origin;
    if (!origin) return true;
    return config.allowedOrigins.includes(origin);
  }

  /** The CSRF secret of the session, if the request carries a valid one. */
  function csrfOk(request: FastifyRequest, session: SessionRow): boolean {
    const header = request.headers[CSRF_HEADER];
    const value = Array.isArray(header) ? header[0] : header;
    if (typeof value !== 'string' || value.length === 0) return false;
    return safeEqual(value, session.csrf_secret);
  }

  /** Guard for every state-changing, authenticated route. */
  async function requireAuth(
    request: FastifyRequest,
    reply: FastifyReply,
  ): Promise<AuthContext | null> {
    if (!originAllowed(request)) {
      fail(reply, 403, 'origin_not_allowed', 'This origin may not call the API.');
      return null;
    }
    const auth = await loadSession(request, deps);
    if (!auth) {
      fail(reply, 401, 'unauthenticated', 'Sign in to continue.');
      return null;
    }
    const method = request.method.toUpperCase();
    if (method !== 'GET' && method !== 'HEAD' && method !== 'OPTIONS') {
      if (!csrfOk(request, auth.session)) {
        fail(reply, 403, 'csrf_failed', 'The request could not be verified. Reload the page.');
        return null;
      }
    }
    return auth;
  }

  /** Guard for a route that only needs a logged-in user. */
  async function requireUser(
    request: FastifyRequest,
    reply: FastifyReply,
  ): Promise<AuthContext | null> {
    const auth = await requireAuth(request, reply);
    if (!auth) return null;
    await db.query('UPDATE sessions SET last_seen_at = $2 WHERE id = $1', [
      auth.session.id,
      clock.now(),
    ]);
    return auth;
  }

  /** The membership of a user in a circle, if any. */
  async function membershipOf(
    userId: string,
    circleId: string,
  ): Promise<MembershipRow | null> {
    return db.one<MembershipRow>(
      `SELECT id, circle_id, user_id, role, status, seat_status, joined_at,
              left_at, removed_at, seat_held_until
         FROM memberships
        WHERE circle_id = $1 AND user_id = $2`,
      [circleId, userId],
    );
  }

  /** Load a circle the user may read. */
  async function circleFor(
    userId: string,
    circleId: string,
  ): Promise<{ circle: CircleRow; membership: MembershipRow } | null> {
    const circle = await db.one<CircleRow>(
      `SELECT id, name, owner_user_id, status, max_members, created_at,
              last_activity_at, dissolution_warning_at, closed_at
         FROM circles WHERE id = $1`,
      [circleId],
    );
    if (!circle) return null;
    const membership = await membershipOf(userId, circleId);
    if (!membership) return null;
    return { circle, membership };
  }

  /** Touch the activity stamp of a circle so the inactivity clock restarts. */
  async function touchCircle(circleId: string): Promise<void> {
    await db.query('UPDATE circles SET last_activity_at = $2, updated_at = $2 WHERE id = $1', [
      circleId,
      clock.now(),
    ]);
  }

  /* ------------------------------------------------------------- health */

  app.get('/api/health', async (_request, reply) => {
    const healthy = await db.query('SELECT 1');
    return reply.send({
      ok: healthy.length > 0,
      service: 'lumigreet',
      time: clock.now().toISOString(),
    });
  });

  /** The public configuration the browser needs before it can log in. */
  app.get('/api/config', async (_request, reply) => {
    return reply.send({
      termsVersion: TERMS_VERSION,
      rpId: config.rpId,
      rpName: config.rpName,
      maxCircleMembers: config.maxCircleMembers,
      maxPostChars: config.maxPostChars,
      postTtlHours: config.postTtlHours,
      pushPublicKey: deps.push?.publicKey ?? config.vapidPublicKey,
      pushEnabled: Boolean(deps.push?.publicKey ?? config.vapidPublicKey),
    });
  });

  /* ---------------------------------------------------------- usernames */

  app.get('/api/username/:username/available', async (request, reply) => {
    const params = request.params as { username: string };
    const result = validateUsername(params.username);
    if (!result.ok) {
      return fail(reply, 400, result.code, result.message, result.field);
    }
    const taken = await db.one<{ id: string }>(
      'SELECT id FROM users WHERE username_lower = $1',
      [result.canonical],
    );
    return reply.send({ available: !taken, username: result.username });
  });

  /* -------------------------------------------------------------- signup */

  /** Step 1 of the sign-up: check the username and hand out a challenge. */
  app.post('/api/auth/register/options', async (request, reply) => {
    if (!originAllowed(request)) {
      return fail(reply, 403, 'origin_not_allowed', 'This origin may not call the API.');
    }

    const payload = body(request);
    const result = validateUsername(payload.username);
    if (!result.ok) {
      return fail(reply, 400, result.code, result.message, result.field);
    }

    const address = clientAddress(request, config);
    const limit = hitRateLimit(`signup:${address}`, {
      limit: config.signupRateLimit,
      windowMs: config.signupRateWindowMinutes * 60 * 1000,
    });
    if (!limit.allowed) {
      reply.header('retry-after', String(limit.retryAfter));
      return fail(reply, 429, 'rate_limited', 'Too many sign-up attempts. Try again later.');
    }

    const taken = await db.one<{ id: string }>(
      'SELECT id FROM users WHERE username_lower = $1',
      [result.canonical],
    );
    if (taken) {
      return fail(reply, 409, 'username_unavailable', 'That username is not available.', 'username');
    }

    const webauthn = await loadWebauthn();
    if (!webauthn) {
      return fail(reply, 503, 'passkeys_unavailable', 'Passkeys are not available right now.');
    }

    const challenge = base64url(randomBytes(32));
    const userHandle = uuidToBase64url(randomBytes(16).toString('hex'));

    rememberChallenge(
      `registration:${result.canonical}`,
      {
        challenge,
        kind: 'registration',
        username: result.username,
        expiresAt: clock.now().getTime() + 5 * 60 * 1000,
      },
      deps,
    );

    const options = await webauthn.generateRegistrationOptions({
      rpName: config.rpName,
      rpID: config.rpId,
      userID: userHandle,
      userName: result.username,
      userDisplayName: result.username,
      attestationType: 'none',
      excludeCredentials: [],
      authenticatorSelection: {
        residentKey: config.webauthnResidentKey,
        userVerification: config.webauthnUserVerification,
      },
      supportedAlgorithmIDs: [-7, -257],
    });

    return reply.send({ options, challenge });
  });

  /** Step 2 of the sign-up: verify the attestation and create the account. */
  app.post('/api/auth/register/verify', async (request, reply) => {
    if (!originAllowed(request)) {
      return fail(reply, 403, 'origin_not_allowed', 'This origin may not call the API.');
    }

    const payload = body(request);
    const result = validateUsername(payload.username);
    if (!result.ok) {
      return fail(reply, 400, result.code, result.message, result.field);
    }
    if (payload.adultConfirmed !== true) {
      return fail(reply, 400, 'adult_confirmation_required', 'You have to confirm that you are an adult.', 'adultConfirmed');
    }
    if (payload.termsAccepted !== true) {
      return fail(reply, 400, 'terms_required', 'You have to accept the terms.', 'termsAccepted');
    }

    const webauthn = await loadWebauthn();
    if (!webauthn) {
      return fail(reply, 503, 'passkeys_unavailable', 'Passkeys are not available right now.');
    }

    const pending = takeChallenge(`registration:${result.canonical}`, deps);
    if (!pending) {
      return fail(reply, 400, 'challenge_expired', 'Start the sign-up again.');
    }

    let verification: Record<string, unknown>;
    try {
      verification = await webauthn.verifyRegistrationResponse({
        response: payload.credential,
        expectedChallenge: pending.challenge,
        expectedOrigin: config.allowedOrigins,
        expectedRPID: config.rpId,
        requireUserVerification: config.webauthnUserVerification === 'required',
      });
    } catch {
      return fail(reply, 400, 'passkey_rejected', 'That passkey could not be verified.');
    }

    const registration = (verification.registrationInfo ?? {}) as {
      credential?: {
        id: string;
        publicKey: string | Uint8Array;
        counter: number;
        transports?: string[];
      };
      credentialDeviceType?: string;
      credentialBackedUp?: boolean;
    };
    const credential = registration.credential;
    if (!credential) {
      return fail(reply, 400, 'passkey_rejected', 'That passkey could not be verified.');
    }

    const publicKey =
      typeof credential.publicKey === 'string'
        ? Buffer.from(credential.publicKey, 'base64url')
        : Buffer.from(credential.publicKey);

    const now = clock.now();
    const user = await db.one<UserRow>(
      `INSERT INTO users (username, terms_version, confirmed_adult_at, is_test, created_at, updated_at)
       VALUES ($1, $2, $3, $4, $5, $5)
       RETURNING id, username, username_lower, terms_version, confirmed_adult_at, is_test, created_at`,
      [
        result.username,
        TERMS_VERSION,
        now,
        config.allowTestClock ? payload.isTest === true : false,
        now,
      ],
    );
    if (!user) {
      return fail(reply, 500, 'signup_failed', 'The account could not be created.');
    }

    await db.query(
      `INSERT INTO credentials (user_id, credential_id, public_key, counter, transports, device_type, backed_up, created_at)
       VALUES ($1, $2, $3, $4, $5, $6, $7, $8)`,
      [
        user.id,
        credential.id,
        publicKey,
        credential.counter ?? 0,
        credential.transports ?? [],
        registration.credentialDeviceType ?? null,
        registration.credentialBackedUp ?? false,
        now,
      ],
    );

    const session = await createSession(deps, user.id, request.headers['user-agent'] ?? null);
    setSessionCookie(reply, session.token, config, config.sessionTtlHours);

    return reply.code(201).send({
      user: { id: user.id, username: user.username },
      csrfToken: session.csrfSecret,
    });
  });

  /* -------------------------------------------------------------- login */

  app.post('/api/auth/login/options', async (request, reply) => {
    if (!originAllowed(request)) {
      return fail(reply, 403, 'origin_not_allowed', 'This origin may not call the API.');
    }
    const webauthn = await loadWebauthn();
    if (!webauthn) {
      return fail(reply, 503, 'passkeys_unavailable', 'Passkeys are not available right now.');
    }

    const challenge = base64url(randomBytes(32));
    rememberChallenge(
      'authentication',
      { challenge, kind: 'authentication', expiresAt: clock.now().getTime() + 5 * 60 * 1000 },
      deps,
    );

    const options = await webauthn.generateAuthenticationOptions({
      rpID: config.rpId,
      userVerification: config.webauthnUserVerification,
      allowCredentials: [],
    });

    return reply.send({ options, challenge });
  });

  app.post('/api/auth/login/verify', async (request, reply) => {
    if (!originAllowed(request)) {
      return fail(reply, 403, 'origin_not_allowed', 'This origin may not call the API.');
    }

    const payload = body(request);
    const credential = payload.credential as
      | { id?: string; rawId?: string; response?: { clientDataJSON?: string } }
      | undefined;
    const credentialId = credential?.id ?? credential?.rawId;
    if (!credentialId) {
      return fail(reply, 400, 'credential_required', 'The passkey is missing.');
    }

    const webauthn = await loadWebauthn();
    if (!webauthn) {
      return fail(reply, 503, 'passkeys_unavailable', 'Passkeys are not available right now.');
    }

    const pending = takeChallenge('authentication', deps);
    if (!pending) {
      return fail(reply, 400, 'challenge_expired', 'Start the sign-in again.');
    }

    const stored = await db.one<{
      id: string;
      user_id: string;
      public_key: Buffer;
      counter: string | number;
      transports: string[] | null;
      revoked_at: Date | null;
    }>(
      `SELECT id, user_id, public_key, counter, transports, revoked_at
         FROM credentials WHERE credential_id = $1`,
      [credentialId],
    );
    if (!stored || stored.revoked_at) {
      return fail(reply, 401, 'unknown_passkey', 'That passkey is not known.');
    }

    let verification: Record<string, unknown>;
    try {
      verification = await webauthn.verifyAuthenticationResponse({
        response: payload.credential,
        expectedChallenge: pending.challenge,
        expectedOrigin: config.allowedOrigins,
        expectedRPID: config.rpId,
        credential: {
          id: stored.id,
          publicKey: new Uint8Array(stored.public_key),
          counter: Number(stored.counter),
          transports: stored.transports ?? undefined,
        },
        requireUserVerification: config.webauthnUserVerification === 'required',
      });
    } catch {
      return fail(reply, 401, 'passkey_rejected', 'That passkey could not be verified.');
    }

    const authentication = (verification.authenticationInfo ?? {}) as {
      newCounter?: number;
    };
    await db.query(
      'UPDATE credentials SET counter = $2, last_used_at = $3 WHERE id = $1',
      [stored.id, authentication.newCounter ?? Number(stored.counter), clock.now()],
    );

    const user = await db.one<UserRow>(
      `SELECT id, username, username_lower, terms_version, confirmed_adult_at, is_test, created_at
         FROM users WHERE id = $1`,
      [stored.user_id],
    );
    if (!user) {
      return fail(reply, 401, 'unknown_user', 'That account no longer exists.');
    }

    const session = await createSession(deps, user.id, request.headers['user-agent'] ?? null);
    setSessionCookie(reply, session.token, config, config.sessionTtlHours);

    return reply.send({
      user: { id: user.id, username: user.username },
      csrfToken: session.csrfSecret,
    });
  });

  app.post('/api/auth/logout', async (request, reply) => {
    const auth = await loadSession(request, deps);
    if (auth) {
      await db.query('UPDATE sessions SET revoked_at = $2 WHERE id = $1', [
        auth.session.id,
        clock.now(),
      ]);
    }
    clearSessionCookie(reply, config);
    return reply.send({ ok: true });
  });

  /** Who am I - the user, the CSRF secret and the circles the user is in. */
  app.get('/api/me', async (request, reply) => {
    const auth = await requireUser(request, reply);
    if (!auth) return reply;

    const memberships = await db.query<
      MembershipRow & { circle_name: string; circle_status: string }
    >(
      `SELECT m.id, m.circle_id, m.user_id, m.role, m.status, m.seat_status,
              m.joined_at, m.left_at, m.removed_at, m.seat_held_until,
              c.name AS circle_name, c.status AS circle_status
         FROM memberships m
         JOIN circles c ON c.id = m.circle_id
        WHERE m.user_id = $1
        ORDER BY m.joined_at DESC`,
      [auth.user.id],
    );

    return reply.send({
      user: { id: auth.user.id, username: auth.user.username },
      csrfToken: auth.session.csrf_secret,
      circles: memberships.map((row) => ({
        id: row.circle_id,
        name: row.circle_name,
        role: row.role,
        status: row.status,
        seatStatus: row.seat_status,
        circleStatus: row.circle_status,
        seatHeldUntil: row.seat_held_until,
      })),
    });
  });

  /* ------------------------------------------------------------- circles */

  app.post('/api/circles', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const address = clientAddress(request, config);
    const limit = hitRateLimit(`circle:${auth.user.id}:${address}`, {
      limit: config.circleCreationRateLimit,
      windowMs: config.circleCreationRateWindowMinutes * 60 * 1000,
    });
    if (!limit.allowed) {
      reply.header('retry-after', String(limit.retryAfter));
      return fail(reply, 429, 'rate_limited', 'You are creating circles too quickly.');
    }

    const payload = body(request);
    const name = str(payload.name)?.trim() ?? '';
    if (name.length < 1 || name.length > 40) {
      return fail(reply, 400, 'name_invalid', 'A circle needs a name of up to 40 characters.', 'name');
    }

    const now = clock.now();
    const circle = await db.one<CircleRow>(
      `INSERT INTO circles (name, owner_user_id, status, max_members, created_at, updated_at, last_activity_at)
       VALUES ($1, $2, 'active', $3, $4, $4, $4)
       RETURNING id, name, owner_user_id, status, max_members, created_at, last_activity_at, dissolution_warning_at, closed_at`,
      [name, auth.user.id, config.maxCircleMembers, now],
    );
    if (!circle) {
      return fail(reply, 500, 'circle_failed', 'The circle could not be created.');
    }

    await db.query(
      `INSERT INTO memberships (circle_id, user_id, role, status, seat_status, joined_at)
       VALUES ($1, $2, 'owner', 'active', 'occupied', $3)`,
      [circle.id, auth.user.id, now],
    );

    return reply.code(201).send({ circle: { id: circle.id, name: circle.name } });
  });

  app.get('/api/circles', async (request, reply) => {
    const auth = await requireUser(request, reply);
    if (!auth) return reply;

    const rows = await db.query<
      CircleRow & { role: string; status: string; member_count: string }
    >(
      `SELECT c.id, c.name, c.owner_user_id, c.status, c.max_members, c.created_at,
              c.last_activity_at, c.dissolution_warning_at, c.closed_at,
              m.role, m.status AS membership_status,
              (SELECT count(*) FROM memberships mm
                WHERE mm.circle_id = c.id AND mm.status = 'active') AS member_count
         FROM memberships m
         JOIN circles c ON c.id = m.circle_id
        WHERE m.user_id = $1
        ORDER BY m.joined_at DESC`,
      [auth.user.id],
    );

    return reply.send({
      circles: rows.map((row) => ({
        id: row.id,
        name: row.name,
        role: row.role,
        status: row.membership_status,
        circleStatus: row.status,
        memberCount: Number(row.member_count),
        maxMembers: row.max_members,
        lastActivityAt: row.last_activity_at,
      })),
    });
  });

  app.get('/api/circles/:circleId', async (request, reply) => {
    const auth = await requireUser(request, reply);
    if (!auth) return reply;

    const { circleId } = request.params as { circleId: string };
    const found = await circleFor(auth.user.id, circleId);
    if (!found) {
      return fail(reply, 404, 'circle_not_found', 'That circle does not exist.');
    }

    const members = await db.query<{
      user_id: string;
      username: string;
      role: string;
      status: string;
      joined_at: Date;
    }>(
      `SELECT m.user_id, u.username, m.role, m.status, m.joined_at
         FROM memberships m
         JOIN users u ON u.id = m.user_id
        WHERE m.circle_id = $1 AND m.status = 'active'
        ORDER BY m.joined_at ASC`,
      [circleId],
    );

    return reply.send({
      circle: {
        id: found.circle.id,
        name: found.circle.name,
        status: found.circle.status,
        role: found.membership.role,
        maxMembers: found.circle.max_members,
        dissolutionWarningAt: found.circle.dissolution_warning_at,
        members: members.map((member) => ({
          userId: member.user_id,
          username: member.username,
          role: member.role,
          joinedAt: member.joined_at,
        })),
      },
    });
  });

  /* ------------------------------------------------------------- invites */

  app.post('/api/circles/:circleId/invites', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const { circleId } = request.params as { circleId: string };
    const found = await circleFor(auth.user.id, circleId);
    if (!found) {
      return fail(reply, 404, 'circle_not_found', 'That circle does not exist.');
    }
    if (found.membership.role !== 'owner' || found.membership.status !== 'active') {
      return fail(reply, 403, 'not_allowed', 'Only the circle owner can invite people.');
    }
    if (found.circle.status !== 'active') {
      return fail(reply, 409, 'circle_not_active', 'This circle is not accepting new members.');
    }

    const occupied = await db.one<{ count: string }>(
      `SELECT count(*)::text AS count FROM memberships
        WHERE circle_id = $1 AND seat_status = 'occupied'`,
      [circleId],
    );
    if (Number(occupied?.count ?? 0) >= found.circle.max_members) {
      return fail(reply, 409, 'circle_full', 'This circle is full.');
    }

    const token = generateInviteToken();
    const now = clock.now();
    const expiresAt = inviteExpiresAt(now, config.inviteTtlHours);

    const invite = await db.one<{ id: string; expires_at: Date }>(
      `INSERT INTO invites (circle_id, token_hash, created_by_user_id, created_at, expires_at)
       VALUES ($1, $2, $3, $4, $5)
       RETURNING id, expires_at`,
      [circleId, hashInviteToken(token), auth.user.id, now, expiresAt],
    );
    if (!invite) {
      return fail(reply, 500, 'invite_failed', 'The invite could not be created.');
    }

    return reply.code(201).send({
      invite: {
        id: invite.id,
        token,
        expiresAt: invite.expires_at,
        url: `${config.publicUrl}/invite/${token}`,
      },
    });
  });

  app.get('/api/circles/:circleId/invites', async (request, reply) => {
    const auth = await requireUser(request, reply);
    if (!auth) return reply;

    const { circleId } = request.params as { circleId: string };
    const found = await circleFor(auth.user.id, circleId);
    if (!found) {
      return fail(reply, 404, 'circle_not_found', 'That circle does not exist.');
    }
    if (found.membership.role !== 'owner') {
      return fail(reply, 403, 'not_allowed', 'Only the circle owner can see the invites.');
    }

    const invites = await db.query<{
      id: string;
      created_at: Date;
      expires_at: Date;
      used_at: Date | null;
      revoked_at: Date | null;
    }>(
      `SELECT id, created_at, expires_at, used_at, revoked_at
         FROM invites WHERE circle_id = $1
        ORDER BY created_at DESC`,
      [circleId],
    );

    return reply.send({
      invites: invites.map((invite) => ({
        id: invite.id,
        createdAt: invite.created_at,
        expiresAt: invite.expires_at,
        used: Boolean(invite.used_at),
        revoked: Boolean(invite.revoked_at),
      })),
    });
  });

  app.delete('/api/invites/:inviteId', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const { inviteId } = request.params as { inviteId: string };
    const invite = await db.one<{ id: string; circle_id: string }>(
      'SELECT id, circle_id FROM invites WHERE id = $1',
      [inviteId],
    );
    if (!invite) {
      return fail(reply, 404, 'invite_not_found', 'That invite does not exist.');
    }
    const found = await circleFor(auth.user.id, invite.circle_id);
    if (!found || found.membership.role !== 'owner') {
      return fail(reply, 403, 'not_allowed', 'Only the circle owner can revoke an invite.');
    }

    await db.query('UPDATE invites SET revoked_at = $2 WHERE id = $1', [
      inviteId,
      clock.now(),
    ]);
    return reply.send({ ok: true });
  });

  /** Accept an invite: this is how a new member joins a circle. */
  app.post('/api/invites/accept', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const payload = body(request);
    const token = str(payload.token)?.trim();
    if (!token) {
      return fail(reply, 400, 'token_required', 'The invite is missing.', 'token');
    }

    const invite = await db.one<{
      id: string;
      circle_id: string;
      expires_at: Date;
      used_at: Date | null;
      revoked_at: Date | null;
    }>(
      `SELECT id, circle_id, expires_at, used_at, revoked_at
         FROM invites WHERE token_hash = $1`,
      [hashInviteToken(token)],
    );
    if (!invite) {
      return fail(reply, 404, 'invite_not_found', 'That invite does not exist.');
    }

    const now = clock.now();
    if (invite.used_at) {
      return fail(reply, 409, 'invite_used', 'That invite has already been used.');
    }
    if (invite.revoked_at) {
      return fail(reply, 410, 'invite_revoked', 'That invite is no longer valid.');
    }
    if (invite.expires_at.getTime() <= now.getTime()) {
      return fail(reply, 410, 'invite_expired', 'That invite has expired.');
    }

    const circle = await db.one<CircleRow>(
      `SELECT id, name, owner_user_id, status, max_members, created_at,
              last_activity_at, dissolution_warning_at, closed_at
         FROM circles WHERE id = $1`,
      [invite.circle_id],
    );
    if (!circle || circle.status !== 'active') {
      return fail(reply, 409, 'circle_not_active', 'This circle is not accepting new members.');
    }

    const existing = await membershipOf(auth.user.id, circle.id);
    if (existing && existing.status === 'active') {
      return fail(reply, 409, 'already_a_member', 'You are already in this circle.');
    }

    const occupied = await db.one<{ count: string }>(
      `SELECT count(*)::text AS count FROM memberships
        WHERE circle_id = $1 AND seat_status = 'occupied'`,
      [circle.id],
    );
    if (Number(occupied?.count ?? 0) >= circle.max_members) {
      return fail(reply, 409, 'circle_full', 'This circle is full.');
    }

    await db.transaction(async (client) => {
      if (existing) {
        await client.query(
          `UPDATE memberships
              SET status = 'active', seat_status = 'occupied', joined_at = $2,
                  left_at = NULL, removed_at = NULL, seat_held_until = NULL
            WHERE id = $1`,
          [existing.id, now],
        );
      } else {
        await client.query(
          `INSERT INTO memberships (circle_id, user_id, role, status, seat_status, joined_at)
           VALUES ($1, $2, 'member', 'active', 'occupied', $3)`,
          [circle.id, auth.user.id, now],
        );
      }
      await client.query(
        'UPDATE invites SET used_at = $2, used_by_user_id = $3 WHERE id = $1',
        [invite.id, now, auth.user.id],
      );
    });

    await touchCircle(circle.id);

    return reply.send({ circle: { id: circle.id, name: circle.name } });
  });

  /* ----------------------------------------------------------- membership */

  /** Leave a circle. The seat is held for 24 hours so the member can come back. */
  app.post('/api/circles/:circleId/leave', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const { circleId } = request.params as { circleId: string };
    const found = await circleFor(auth.user.id, circleId);
    if (!found) {
      return fail(reply, 404, 'circle_not_found', 'That circle does not exist.');
    }
    if (found.membership.status !== 'active') {
      return fail(reply, 409, 'not_a_member', 'You are not a member of this circle.');
    }

    const now = clock.now();
    const holdUntil = seatHeldUntil(now, config.seatHoldHours);

    if (found.membership.role === 'owner') {
      // The owner does not disappear: the circle waits for a successor.
      await db.query(
        `UPDATE memberships
            SET status = 'left', seat_status = 'held', left_at = $2, seat_held_until = $3
          WHERE id = $1`,
        [found.membership.id, now, holdUntil],
      );
      await db.query(
        `UPDATE circles SET status = 'succession', reclaim_until = $2, updated_at = $3
          WHERE id = $1`,
        [circleId, holdUntil, now],
      );
    } else {
      await db.query(
        `UPDATE memberships
            SET status = 'left', seat_status = 'held', left_at = $2, seat_held_until = $3
          WHERE id = $1`,
        [found.membership.id, now, holdUntil],
      );
    }

    return reply.send({ ok: true, seatHeldUntil: holdUntil });
  });

  /** Come back to a circle whose seat is still held. */
  app.post('/api/circles/:circleId/rejoin', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const { circleId } = request.params as { circleId: string };
    const found = await circleFor(auth.user.id, circleId);
    if (!found) {
      return fail(reply, 404, 'circle_not_found', 'That circle does not exist.');
    }
    if (found.membership.status === 'active') {
      return reply.send({ ok: true, circle: { id: found.circle.id } });
    }

    const view = {
      userId: auth.user.id,
      role: found.membership.role,
      status: found.membership.status,
      joinedAt: found.membership.joined_at,
      leftAt: found.membership.left_at,
      seatHeldUntil: found.membership.seat_held_until,
      removedAt: found.membership.removed_at,
    };
    if (!canRejoin(view, clock.now())) {
      return fail(reply, 409, 'seat_gone', 'Your seat is gone. You need a new invite.');
    }

    await db.query(
      `UPDATE memberships
          SET status = 'active', seat_status = 'occupied', joined_at = $2,
              left_at = NULL, seat_held_until = NULL
        WHERE id = $1`,
      [found.membership.id, clock.now()],
    );
    await touchCircle(circleId);

    return reply.send({ ok: true, circle: { id: found.circle.id } });
  });

  /* --------------------------------------------------------------- posts */

  app.get('/api/circles/:circleId/feed', async (request, reply) => {
    const auth = await requireUser(request, reply);
    if (!auth) return reply;

    const { circleId } = request.params as { circleId: string };
    const found = await circleFor(auth.user.id, circleId);
    if (!found) {
      return fail(reply, 404, 'circle_not_found', 'That circle does not exist.');
    }
    if (found.membership.status !== 'active') {
      return fail(reply, 403, 'not_a_member', 'You are not a member of this circle.');
    }

    const rows = await db.query<{
      id: string;
      body: string;
      created_at: Date;
      expires_at: Date;
      deleted_at: Date | null;
      author_user_id: string;
      author_username: string;
      helped_count: string;
      helped_by_me: boolean;
    }>(
      `SELECT p.id, p.body, p.created_at, p.expires_at, p.deleted_at,
              p.author_user_id, u.username AS author_username,
              (SELECT count(*) FROM helped h WHERE h.post_id = p.id) AS helped_count,
              EXISTS (SELECT 1 FROM helped h2
                       WHERE h2.post_id = p.id AND h2.user_id = $2) AS helped_by_me
         FROM posts p
         JOIN users u ON u.id = p.author_user_id
        WHERE p.circle_id = $1
        ORDER BY p.created_at DESC
        LIMIT 200`,
      [circleId, auth.user.id],
    );

    const visible = visiblePosts(
      rows.map((row) => ({
        id: row.id,
        createdAt: row.created_at,
        expiresAt: row.expires_at,
        deletedAt: row.deleted_at,
        authorId: row.author_user_id,
      })),
      clock.now(),
      FEED_LIMIT,
    );
    const visibleIds = new Set(visible.map((post) => post.id));

    const prompt = await db.one<{ text: string; prompt_date: Date }>(
      `SELECT text, prompt_date FROM prompts
        WHERE circle_id = $1 ORDER BY prompt_date DESC LIMIT 1`,
      [circleId],
    );

    await touchCircle(circleId);

    return reply.send({
      circle: { id: found.circle.id, name: found.circle.name },
      prompt: prompt ? { text: prompt.text, date: prompt.prompt_date } : null,
      posts: rows
        .filter((row) => visibleIds.has(row.id))
        .map((row) => ({
          id: row.id,
          body: row.body,
          authorId: row.author_user_id,
          authorUsername: row.author_username,
          createdAt: row.created_at,
          expiresAt: row.expires_at,
          helpedCount: Number(row.helped_count),
          helpedByMe: row.helped_by_me,
        })),
      endLine: FEED_END_LINE,
    });
  });

  app.post('/api/circles/:circleId/posts', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const { circleId } = request.params as { circleId: string };
    const found = await circleFor(auth.user.id, circleId);
    if (!found) {
      return fail(reply, 404, 'circle_not_found', 'That circle does not exist.');
    }
    if (found.membership.status !== 'active') {
      return fail(reply, 403, 'not_a_member', 'You are not a member of this circle.');
    }
    if (found.circle.status === 'closed') {
      return fail(reply, 409, 'circle_closed', 'This circle is closed.');
    }

    const payload = body(request);
    const text = str(payload.body)?.trim() ?? '';
    if (text.length === 0) {
      return fail(reply, 400, 'post_empty', 'A post cannot be empty.', 'body');
    }
    if (text.length > config.maxPostChars) {
      return fail(reply, 400, 'post_too_long', `A post may hold ${config.maxPostChars} characters.`, 'body');
    }

    const now = clock.now();
    const expiresAt = postExpiresAt(now, config.postTtlHours);

    const post = await db.one<{ id: string; created_at: Date; expires_at: Date }>(
      `INSERT INTO posts (circle_id, author_user_id, body, created_at, expires_at)
       VALUES ($1, $2, $3, $4, $5)
       RETURNING id, created_at, expires_at`,
      [circleId, auth.user.id, text, now, expiresAt],
    );
    if (!post) {
      return fail(reply, 500, 'post_failed', 'The post could not be saved.');
    }

    await touchCircle(circleId);

    return reply.code(201).send({
      post: {
        id: post.id,
        body: text,
        authorId: auth.user.id,
        authorUsername: auth.user.username,
        createdAt: post.created_at,
        expiresAt: post.expires_at,
        helpedCount: 0,
        helpedByMe: false,
      },
    });
  });

  /** Delete a post: the author or the circle owner may do it. */
  app.delete('/api/posts/:postId', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const { postId } = request.params as { postId: string };
    const post = await db.one<{ id: string; circle_id: string; author_user_id: string }>(
      'SELECT id, circle_id, author_user_id FROM posts WHERE id = $1',
      [postId],
    );
    if (!post) {
      return fail(reply, 404, 'post_not_found', 'That post does not exist.');
    }

    const membership = await membershipOf(auth.user.id, post.circle_id);
    if (!membership || membership.status !== 'active') {
      return fail(reply, 403, 'not_allowed', 'You may not delete that post.');
    }
    const isOwnerOfCircle =
      membership.role === 'owner' || post.author_user_id === auth.user.id;
    if (!isOwnerOfCircle) {
      return fail(reply, 403, 'not_allowed', 'You may not delete that post.');
    }

    await db.query('UPDATE posts SET deleted_at = $2 WHERE id = $1', [postId, clock.now()]);
    return reply.send({ ok: true });
  });

  /** Mark a post as helped - the only reaction a circle has. */
  app.post('/api/posts/:postId/helped', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const { postId } = request.params as { postId: string };
    const post = await db.one<{ id: string; circle_id: string }>(
      'SELECT id, circle_id FROM posts WHERE id = $1',
      [postId],
    );
    if (!post) {
      return fail(reply, 404, 'post_not_found', 'That post does not exist.');
    }
    const membership = await membershipOf(auth.user.id, post.circle_id);
    if (!membership || membership.status !== 'active') {
      return fail(reply, 403, 'not_a_member', 'You are not a member of this circle.');
    }

    await db.query(
      `INSERT INTO helped (post_id, user_id, created_at) VALUES ($1, $2, $3)
       ON CONFLICT (post_id, user_id) DO NOTHING`,
      [postId, auth.user.id, clock.now()],
    );

    const count = await db.one<{ count: string }>(
      'SELECT count(*)::text AS count FROM helped WHERE post_id = $1',
      [postId],
    );
    return reply.send({ ok: true, helpedCount: Number(count?.count ?? 0) });
  });

  app.delete('/api/posts/:postId/helped', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const { postId } = request.params as { postId: string };
    await db.query('DELETE FROM helped WHERE post_id = $1 AND user_id = $2', [
      postId,
      auth.user.id,
    ]);
    return reply.send({ ok: true });
  });

  /* ------------------------------------------------------------- reports */

  app.post('/api/reports', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const payload = body(request);
    const reason = str(payload.reason)?.trim() ?? '';
    if (reason.length === 0 || reason.length > 200) {
      return fail(reply, 400, 'reason_required', 'Tell us what happened.', 'reason');
    }
    const targetUserId = str(payload.targetUserId);
    const postId = str(payload.postId);
    if (!targetUserId && !postId) {
      return fail(reply, 400, 'target_required', 'Tell us who or what to report.', 'targetUserId');
    }

    await db.query(
      `INSERT INTO reports (reporter_user_id, target_user_id, post_id, reason, details, created_at, status)
       VALUES ($1, $2, $3, $4, $5, $6, 'open')`,
      [
        auth.user.id,
        targetUserId,
        postId,
        reason,
        str(payload.details)?.slice(0, 1000) ?? null,
        clock.now(),
      ],
    );

    return reply.code(201).send({ ok: true });
  });

  /* --------------------------------------------------------------- push */

  app.post('/api/push/subscribe', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const payload = body(request);
    const endpoint = str(payload.endpoint);
    const keys = payload.keys as { p256dh?: string; auth?: string } | undefined;
    if (!endpoint || !keys?.p256dh || !keys?.auth) {
      return fail(reply, 400, 'subscription_invalid', 'The push subscription is incomplete.');
    }

    await db.query(
      `INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth, created_at)
       VALUES ($1, $2, $3, $4, $5)
       ON CONFLICT (endpoint) DO UPDATE SET user_id = EXCLUDED.user_id,
                                            p256dh = EXCLUDED.p256dh,
                                            auth = EXCLUDED.auth`,
      [auth.user.id, endpoint, keys.p256dh, keys.auth, clock.now()],
    );

    return reply.send({ ok: true });
  });

  app.delete('/api/push/subscribe', async (request, reply) => {
    const auth = await requireAuth(request, reply);
    if (!auth) return reply;

    const payload = body(request);
    const endpoint = str(payload.endpoint);
    if (!endpoint) {
      return fail(reply, 400, 'endpoint_required', 'The push subscription is missing.');
    }
    await db.query('DELETE FROM push_subscriptions WHERE endpoint = $1 AND user_id = $2', [
      endpoint,
      auth.user.id,
    ]);
    return reply.send({ ok: true });
  });

  return app;
}

/** A friendly alias for callers that prefer the "create" spelling. */
export const createRoutes = registerRoutes;
