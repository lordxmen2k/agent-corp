/**
 * LumiGreet - the rules of the Clique MVP.
 *
 * Everything in this file is a pure function of its arguments plus an
 * injectable clock. No database, no network, no `Date.now()` hidden inside a
 * rule. That is what makes the unit tests deterministic and what makes the
 * "what happens at 04:00 on the eighth day" questions answerable.
 *
 * The HTTP layer (routes.ts) reads rows and calls these functions; the worker
 * (worker.ts) does the same for the automated parts.
 */

import { createHash, randomBytes } from 'node:crypto';

/* ------------------------------------------------------------------ clock */

/** The only source of "now" the rules are allowed to use. */
export interface Clock {
  now(): Date;
}

export const systemClock: Clock = {
  now: () => new Date(),
};

/** A clock that can be moved around, used by the tests. */
export function fixedClock(iso: string): Clock {
  const value = new Date(iso);
  return { now: () => new Date(value.getTime()) };
}

export const HOUR_MS = 60 * 60 * 1000;
export const DAY_MS = 24 * HOUR_MS;

/* --------------------------------------------------------------- username */

export const USERNAME_MIN = 3;
export const USERNAME_MAX = 20;
export const USERNAME_PATTERN = /^[A-Za-z0-9_]+$/;

/**
 * Names nobody may take. They are either reserved by the product (admin,
 * support, root) or would let a user impersonate the service.
 */
export const RESERVED_USERNAMES: ReadonlySet<string> = new Set([
  'admin',
  'administrator',
  'root',
  'support',
  'help',
  'helpdesk',
  'staff',
  'team',
  'moderator',
  'mod',
  'operator',
  'system',
  'lumi',
  'lumigreet',
  'official',
  'security',
  'billing',
  'payments',
  'legal',
  'privacy',
  'api',
  'bot',
  'test',
  'everyone',
  'anyone',
  'anonymous',
  'null',
  'undefined',
  'me',
  'you',
  'all',
  'circle',
  'circleowner',
]);

/**
 * Substrings that make a username look like an attack or a piece of spam.
 * The list is deliberately short: it blocks the obvious, it does not try to
 * be a moderation engine.
 */
export const OFFENSIVE_SUBSTRINGS: readonly string[] = [
  'nigg',
  'faggot',
  'retard',
  'rape',
  'hitler',
  'spic',
  'chink',
  'kike',
  'tranny',
  'porn',
  'camgirl',
  'onlyfans',
];

export type UsernameResult =
  | { ok: true; username: string; canonical: string }
  | { ok: false; code: string; message: string; field: 'username' };

/**
 * Validate a username.
 *
 * - 3 to 20 characters, letters / digits / underscore only;
 * - case-insensitive uniqueness is enforced by the database (unique index on
 *   `lower(username)`), this function only normalises;
 * - reserved and offensive names are rejected before the database is asked.
 */
export function validateUsername(input: unknown): UsernameResult {
  if (typeof input !== 'string') {
    return {
      ok: false,
      code: 'username_required',
      message: 'Pick a username.',
      field: 'username',
    };
  }

  const username = input.trim();

  if (username.length < USERNAME_MIN || username.length > USERNAME_MAX) {
    return {
      ok: false,
      code: 'username_length',
      message: `A username has to be between ${USERNAME_MIN} and ${USERNAME_MAX} characters.`,
      field: 'username',
    };
  }

  if (!USERNAME_PATTERN.test(username)) {
    return {
      ok: false,
      code: 'username_charset',
      message: 'A username may only use letters, numbers and underscores.',
      field: 'username',
    };
  }

  const canonical = username.toLowerCase();

  if (RESERVED_USERNAMES.has(canonical)) {
    return {
      ok: false,
      code: 'username_reserved',
      message: 'That username is reserved. Try another one.',
      field: 'username',
    };
  }

  const offensive = OFFENSIVE_SUBSTRINGS.find((needle) => canonical.includes(needle));
  if (offensive) {
    return {
      ok: false,
      code: 'username_unavailable',
      message: 'That username is not available. Try another one.',
      field: 'username',
    };
  }

  return { ok: true, username, canonical };
}

/* ----------------------------------------------------------- invite tokens */

/**
 * A 128-bit URL-safe token. `randomBytes(16)` gives exactly 16 bytes of
 * entropy, base64url encoded to 22 characters.
 */
export function generateInviteToken(): string {
  return randomBytes(16).toString('base64url');
}

/**
 * The server stores only the hash of an invite token. The raw token exists
 * once, in the URL that the inviter shares, and is never logged.
 */
export function hashInviteToken(token: string): string {
  return createHash('sha256').update(token, 'utf8').digest('hex');
}

/** Timing-safe comparison of two hex digests of equal length. */
export function safeEqualHex(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

/** Unused invites expire after seven days. */
export function inviteExpiresAt(createdAt: Date, ttlHours: number): Date {
  return new Date(createdAt.getTime() + ttlHours * HOUR_MS);
}

/* ------------------------------------------------------------------ posts */

/** A post lives for exactly 24 hours after it was written. */
export function postExpiresAt(createdAt: Date, ttlHours: number): Date {
  return new Date(createdAt.getTime() + ttlHours * HOUR_MS);
}

export function isPostExpired(expiresAt: Date, now: Date): boolean {
  return expiresAt.getTime() <= now.getTime();
}

export interface FeedCandidate {
  id: string;
  createdAt: Date;
  expiresAt: Date;
  deletedAt?: Date | null;
  authorId: string;
}

/**
 * The visible window of a feed: newest first, expired and deleted posts
 * removed, and hard-capped in length. The feed is finite on purpose - there
 * is no infinite scroll in the Clique MVP.
 */
export function visiblePosts<T extends FeedCandidate>(
  posts: T[],
  now: Date,
  limit = 50,
): T[] {
  return posts
    .filter((post) => !post.deletedAt && !isPostExpired(post.expiresAt, now))
    .sort((a, b) => b.createdAt.getTime() - a.createdAt.getTime())
    .slice(0, limit);
}

/** The feed ends with this line, so the reader always knows it is over. */
export const FEED_END_LINE = "that's everything for today";

/* ------------------------------------------------------------- membership */

export type MembershipStatus = 'active' | 'left' | 'removed';
export type MembershipRole = 'owner' | 'member';

export interface MembershipView {
  userId: string;
  role: MembershipRole;
  status: MembershipStatus;
  joinedAt: Date;
  leftAt?: Date | null;
  seatHeldUntil?: Date | null;
  removedAt?: Date | null;
}

/** Leaving holds the seat for 24 hours so the member can come back. */
export function seatHeldUntil(leftAt: Date, holdHours: number): Date {
  return new Date(leftAt.getTime() + holdHours * HOUR_MS);
}

/** A member who left may rejoin until their seat hold expires. */
export function canRejoin(membership: MembershipView, now: Date): boolean {
  if (membership.status === 'removed') return false;
  if (membership.status !== 'left') return false;
  if (!membership.seatHeldUntil) return false;
  return membership.seatHeldUntil.getTime() > now.getTime();
}

/** Removal is final: no rejoin, and the seat is freed immediately. */
export function canRejoinAfterRemoval(membership: MembershipView): boolean {
  return membership.status !== 'removed';
}

/* -------------------------------------------------------------- succession */

export interface SuccessionCandidate {
  userId: string;
  joinedAt: Date;
  lastActiveAt?: Date | null;
}

/**
 * When the owner goes, the longest-standing member who has been active
 * within the last seven days is offered the circle. "Longest standing" wins;
 * the seven-day window keeps a circle from being handed to somebody who has
 * been gone for a month.
 */
export function chooseSuccessionCandidate(
  members: SuccessionCandidate[],
  now: Date,
  activityWindowDays = 7,
): SuccessionCandidate | null {
  const windowStart = new Date(now.getTime() - activityWindowDays * DAY_MS);
  const eligible = members.filter((member) => {
    if (!member.lastActiveAt) return true;
    return member.lastActiveAt.getTime() >= windowStart.getTime();
  });
  if (eligible.length === 0) return null;
  const sorted = [...eligible].sort((a, b) => {
    const diff = a.joinedAt.getTime() - b.joinedAt.getTime();
    if (diff !== 0) return diff;
    return a.userId.localeCompare(b.userId);
  });
  return sorted[0] ?? null;
}

/** Fewer than two members means the circle cannot continue. */
export function circleIsTooSmall(activeMemberCount: number): boolean {
  return activeMemberCount < 2;
}

/** The succession ladder is exhausted when nobody can be offered the circle. */
export function ladderExhausted(offer: { status: string } | null): boolean {
  if (!offer) return true;
  return ['expired', 'declined', 'withdrawn', 'rejected'].includes(offer.status);
}

/* ------------------------------------------------------------- dissolution */

export function shouldWarnAboutDissolution(
  lastActivityAt: Date,
  now: Date,
  warnAfterHours: number,
): boolean {
  const idle = now.getTime() - lastActivityAt.getTime();
  return idle >= warnAfterHours * HOUR_MS;
}

export function shouldDissolve(
  lastActivityAt: Date,
  now: Date,
  inactivityHours: number,
): boolean {
  const idle = now.getTime() - lastActivityAt.getTime();
  return idle >= inactivityHours * HOUR_MS;
}

/* ------------------------------------------------------------------ push */

/**
 * The one daily push is sent at a coarse local hour. The exact minute is
 * jittered inside the disclosed window so that the service is not a beacon.
 */
export function dailyPushMinute(
  localHour: number,
  jitterMinutes: number,
  seed: number,
): number {
  if (jitterMinutes <= 0) return 0;
  const bucket = Math.abs(Math.floor(seed)) % (jitterMinutes + 1);
  return bucket;
}

export function coarsePushTime(localHour: number): string {
  const hour = ((localHour % 24) + 24) % 24;
  return `${String(hour).padStart(2, '0')}:00`;
}

/* --------------------------------------------------------------- helpers */

/** SHA-256 of an IP address, so that logs and rate limits hold no address. */
export function hashIp(ip: string): string {
  return createHash('sha256').update(ip, 'utf8').digest('hex');
}

/** A very small fixed-window rate limiter used for the per-IP sign-up cap. */
export interface RateLimitDecision {
  allowed: boolean;
  remaining: number;
  retryAfterSeconds: number;
}

export function rateLimit(
  hits: number[],
  limit: number,
  windowMs: number,
  now: Date,
): RateLimitDecision {
  const cutoff = now.getTime() - windowMs;
  const live = hits.filter((hit) => hit > cutoff);
  if (live.length < limit) {
    return { allowed: true, remaining: limit - live.length - 1, retryAfterSeconds: 0 };
  }
  const oldest = Math.min(...live);
  const retryAfterSeconds = Math.max(1, Math.ceil((oldest + windowMs - now.getTime()) / 1000));
  return { allowed: false, remaining: 0, retryAfterSeconds };
}

/**
 * The light bot check: the WebAuthn challenge has to be older than a couple
 * of seconds when the registration is submitted. A script that fires the
 * whole flow in a few milliseconds fails it.
 */
export function passesBotCheck(challengeIssuedAt: Date, now: Date, minAgeMs = 1500): boolean {
  return now.getTime() - challengeIssuedAt.getTime() >= minAgeMs;
}

/** Terms versions are recorded on the account. */
export const CURRENT_TERMS_VERSION = '2026-01-terms';

/** An 18+ confirmation is a timestamp, never a date of birth. */
export function ageConfirmationRecordedAt(now: Date): Date {
  return new Date(now.getTime());
}
