/**
 * LumiGreet - unit tests for the rules in `backend/src/domain.ts`.
 *
 * Every rule in `domain.ts` is a pure function of its arguments plus an
 * injectable clock, so this suite runs without a database, without a network
 * and without sleeping: "now" is always passed in explicitly and the clock
 * is moved by hand with `fixedClock`. That is what makes the awkward
 * questions - "what happens one millisecond after the post expires?", "can
 * the member who left yesterday come back today?", "who inherits the circle
 * when the owner leaves?" - answerable at all.
 *
 * The file covers every export of `domain.ts`:
 *
 *   clock            systemClock, fixedClock, HOUR_MS, DAY_MS
 *   username         validateUsername, USERNAME_*, RESERVED_USERNAMES,
 *                    OFFENSIVE_SUBSTRINGS
 *   invite tokens    generateInviteToken, hashInviteToken, safeEqualHex,
 *                    inviteExpiresAt
 *   posts            postExpiresAt, isPostExpired, visiblePosts,
 *                    FEED_END_LINE
 *   membership       seatHeldUntil, canRejoin, canRejoinAfterRemoval
 *   succession       chooseSuccessionCandidate, circleIsTooSmall,
 *                    ladderExhausted
 *   dissolution      shouldWarnAboutDissolution, shouldDissolve
 *   push             dailyPushMinute, coarsePushTime
 *   hardening        hashIp, rateLimit, passesBotCheck,
 *                    CURRENT_TERMS_VERSION, ageConfirmationRecordedAt
 *
 * Run with: npm run test:unit
 */

import { describe, expect, it } from 'vitest';

import {
  CURRENT_TERMS_VERSION,
  DAY_MS,
  FEED_END_LINE,
  HOUR_MS,
  OFFENSIVE_SUBSTRINGS,
  RESERVED_USERNAMES,
  USERNAME_MAX,
  USERNAME_MIN,
  USERNAME_PATTERN,
  ageConfirmationRecordedAt,
  canRejoin,
  canRejoinAfterRemoval,
  chooseSuccessionCandidate,
  circleIsTooSmall,
  coarsePushTime,
  dailyPushMinute,
  fixedClock,
  generateInviteToken,
  hashIp,
  hashInviteToken,
  inviteExpiresAt,
  isPostExpired,
  ladderExhausted,
  passesBotCheck,
  postExpiresAt,
  rateLimit,
  safeEqualHex,
  seatHeldUntil,
  shouldDissolve,
  shouldWarnAboutDissolution,
  systemClock,
  validateUsername,
  visiblePosts,
  type FeedCandidate,
  type MembershipView,
  type SuccessionCandidate,
} from '../../backend/src/domain.js';

/** The instant every test starts from: 1 May 2024, 12:00:00 UTC. */
const T0 = '2024-05-01T12:00:00.000Z';

const at = (iso: string): Date => new Date(iso);
const after = (iso: string, ms: number): Date =>
  new Date(new Date(iso).getTime() + ms);
const before = (iso: string, ms: number): Date =>
  new Date(new Date(iso).getTime() - ms);

/* -------------------------------------------------------------------------- */
/* The injectable clock                                                        */
/* -------------------------------------------------------------------------- */

describe('the injectable clock', () => {
  it('exposes the durations the rules are built on', () => {
    expect(HOUR_MS).toBe(60 * 60 * 1000);
    expect(DAY_MS).toBe(24 * HOUR_MS);
    expect(DAY_MS).toBe(86_400_000);
  });

  it('stays where it was put', () => {
    const clock = fixedClock(T0);

    expect(clock.now().toISOString()).toBe(T0);
    expect(clock.now().getTime()).toBe(clock.now().getTime());
  });

  it('hands out a copy so a caller cannot move the clock', () => {
    const clock = fixedClock(T0);
    const stolen = clock.now();

    stolen.setUTCFullYear(1999);

    expect(clock.now().toISOString()).toBe(T0);
  });

  it('does not read the wall clock', () => {
    const clock = fixedClock(T0);

    expect(clock.now().getTime()).toBe(new Date(T0).getTime());
    expect(clock.now().getTime()).not.toBe(Date.now());
  });

  it('exposes a system clock that returns a real, current date', () => {
    expect(systemClock.now()).toBeInstanceOf(Date);
    expect(Number.isNaN(systemClock.now().getTime())).toBe(false);
    expect(Math.abs(systemClock.now().getTime() - Date.now())).toBeLessThan(5_000);
  });

  it('gives the system clock a fresh date on every call', () => {
    const first = systemClock.now();

    first.setUTCFullYear(1970);

    expect(systemClock.now().getUTCFullYear()).not.toBe(1970);
  });
});

/* -------------------------------------------------------------------------- */
/* Username                                                                    */
/* -------------------------------------------------------------------------- */

describe('validateUsername', () => {
  it('publishes the length and charset rules it enforces', () => {
    expect(USERNAME_MIN).toBe(3);
    expect(USERNAME_MAX).toBe(20);
    expect(USERNAME_PATTERN).toBeInstanceOf(RegExp);
    expect(USERNAME_PATTERN.test('Ada_Lovelace9')).toBe(true);
    expect(USERNAME_PATTERN.test('ada lovelace')).toBe(false);
  });

  it('accepts a plain username and returns the canonical lower-case form', () => {
    const result = validateUsername('Ada_Lovelace9');

    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.username).toBe('Ada_Lovelace9');
    expect(result.canonical).toBe('ada_lovelace9');
  });

  it('trims surrounding whitespace before validating', () => {
    const result = validateUsername('   ada   ');

    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.username).toBe('ada');
    expect(result.canonical).toBe('ada');
  });

  it('rejects a missing username', () => {
    const result = validateUsername(undefined);

    expect(result).toMatchObject({
      ok: false,
      code: 'username_required',
      field: 'username',
    });
  });

  it('rejects a username that is not a string', () => {
    for (const bad of [42, null, true, { username: 'ada' }, ['ada']]) {
      expect(validateUsername(bad)).toMatchObject({
        ok: false,
        code: 'username_required',
      });
    }
  });

  it('rejects a username shorter than three characters', () => {
    expect(validateUsername('ab')).toMatchObject({ ok: false, code: 'username_length' });
    expect(validateUsername('  a  ')).toMatchObject({ ok: false, code: 'username_length' });
  });

  it('accepts exactly the minimum length', () => {
    const result = validateUsername('a'.repeat(USERNAME_MIN));

    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.username).toHaveLength(USERNAME_MIN);
  });

  it('accepts exactly the maximum length and rejects one more', () => {
    const longest = 'a'.repeat(USERNAME_MAX);

    expect(longest).toHaveLength(20);
    expect(validateUsername(longest).ok).toBe(true);
    expect(validateUsername('a'.repeat(USERNAME_MAX + 1))).toMatchObject({
      ok: false,
      code: 'username_length',
    });
  });

  it('rejects anything that is not a letter, a digit or an underscore', () => {
    for (const bad of [
      'ada lovelace',
      'ada-lovelace',
      'ada.lovelace',
      'ada@example',
      'ada!',
      'adaé',
      'ada\tlovelace',
      'ada\nlovelace',
      '日本語',
      'ada ',
    ]) {
      expect(validateUsername(bad)).toMatchObject({ ok: false, code: 'username_charset' });
    }
  });

  it('rejects reserved names whatever their case', () => {
    for (const reserved of RESERVED_USERNAMES) {
      expect(validateUsername(reserved)).toMatchObject({
        ok: false,
        code: 'username_reserved',
        field: 'username',
      });
      expect(validateUsername(reserved.toUpperCase())).toMatchObject({
        ok: false,
        code: 'username_reserved',
      });
    }
  });

  it('keeps a list of reserved names that blocks the obvious impersonation', () => {
    for (const name of ['admin', 'root', 'support', 'system', 'official', 'api', 'bot']) {
      expect(RESERVED_USERNAMES.has(name)).toBe(true);
    }
  });

  it('rejects offensive names', () => {
    for (const needle of OFFENSIVE_SUBSTRINGS) {
      const name = `x${needle}y`;

      expect(name).toMatch(USERNAME_PATTERN);
      expect(validateUsername(name)).toMatchObject({
        ok: false,
        code: 'username_unavailable',
      });
    }
  });

  it('keeps a non-empty list of offensive substrings', () => {
    expect(OFFENSIVE_SUBSTRINGS.length).toBeGreaterThan(0);
    expect(OFFENSIVE_SUBSTRINGS).toContain('porn');
  });

  it('always explains itself with a readable message', () => {
    const result = validateUsername('ad');

    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.message.length).toBeGreaterThan(0);
    expect(result.field).toBe('username');
  });

  it('gives every failure the same shape', () => {
    const failures = [
      validateUsername(undefined),
      validateUsername('ab'),
      validateUsername('ada lovelace'),
      validateUsername('admin'),
      validateUsername('xporny'),
    ];

    for (const failure of failures) {
      expect(failure.ok).toBe(false);
      if (failure.ok) continue;
      expect(typeof failure.code).toBe('string');
      expect(failure.code.length).toBeGreaterThan(0);
      expect(typeof failure.message).toBe('string');
      expect(failure.field).toBe('username');
    }
  });

  it('normalises the case so the unique index sees one spelling', () => {
    const lower = validateUsername('Grace_Hopper');
    const upper = validateUsername('GRACE_HOPPER');

    expect(lower.ok && upper.ok).toBe(true);
    if (!lower.ok || !upper.ok) return;
    expect(lower.canonical).toBe(upper.canonical);
    expect(lower.canonical).toBe('grace_hopper');
  });

  it('checks the length before the charset so the message is the useful one', () => {
    expect(validateUsername('a b').code).toBe('username_length');
    expect(validateUsername('a b c').code).toBe('username_charset');
  });
});

/* -------------------------------------------------------------------------- */
/* Invite tokens                                                               */
/* -------------------------------------------------------------------------- */

describe('invite tokens', () => {
  it('generates a 128-bit URL-safe token', () => {
    const token = generateInviteToken();

    expect(token).toMatch(/^[A-Za-z0-9_-]{22}$/);
    expect(Buffer.from(token, 'base64url')).toHaveLength(16);
  });

  it('never repeats a token', () => {
    const tokens = new Set(Array.from({ length: 500 }, () => generateInviteToken()));

    expect(tokens.size).toBe(500);
  });

  it('stores only the hash of the token', () => {
    const token = generateInviteToken();
    const hash = hashInviteToken(token);

    expect(hash).toMatch(/^[0-9a-f]{64}$/);
    expect(hash).not.toContain(token);
    expect(hashInviteToken(token)).toBe(hash);
  });

  it('gives different hashes to different tokens', () => {
    expect(hashInviteToken('token-a')).not.toBe(hashInviteToken('token-b'));
  });

  it('hashes the empty token without complaining', () => {
    expect(hashInviteToken('')).toMatch(/^[0-9a-f]{64}$/);
  });

  it('compares two hashes safely', () => {
    const a = hashInviteToken('token-a');
    const b = hashInviteToken('token-b');

    expect(safeEqualHex(a, a)).toBe(true);
    expect(safeEqualHex(a, b)).toBe(false);
  });

  it('refuses a hash of a different length instead of throwing', () => {
    const a = hashInviteToken('token-a');

    expect(safeEqualHex(a, a.slice(0, 32))).toBe(false);
    expect(safeEqualHex(a, `${a}0`)).toBe(false);
    expect(safeEqualHex('', '')).toBe(true);
  });

  it('is not fooled by a hash that only differs in one character', () => {
    const a = hashInviteToken('token-a');
    const b = `${a.slice(0, 63)}${a.endsWith('0') ? '1' : '0'}`;

    expect(safeEqualHex(a, b)).toBe(false);
  });

  it('expires an unused invite after seven days', () => {
    const created = at(T0);

    expect(inviteExpiresAt(created, 168).getTime()).toBe(created.getTime() + 7 * DAY_MS);
  });

  it('expires an unused invite at the moment it was created plus the ttl', () => {
    const created = at(T0);
    const expires = inviteExpiresAt(created, 168);

    expect(expires.toISOString()).toBe('2024-05-08T12:00:00.000Z');
  });

  it('honours any ttl it is given', () => {
    const created = at(T0);

    expect(inviteExpiresAt(created, 1).toISOString()).toBe('2024-05-01T13:00:00.000Z');
    expect(inviteExpiresAt(created, 0).toISOString()).toBe(T0);
  });
});

/* -------------------------------------------------------------------------- */
/* Posts                                                                       */
/* -------------------------------------------------------------------------- */

describe('post lifetime', () => {
  it('expires a post exactly 24 hours after it was written', () => {
    const created = at(T0);

    expect(postExpiresAt(created, 24).getTime()).toBe(created.getTime() + 24 * HOUR_MS);
    expect(postExpiresAt(created, 24).toISOString()).toBe('2024-05-02T12:00:00.000Z');
  });

  it('treats the expiry instant itself as expired', () => {
    const expiresAt = postExpiresAt(at(T0), 24);

    expect(isPostExpired(expiresAt, before(T0, 24 * HOUR_MS))).toBe(false);
    expect(isPostExpired(expiresAt, expiresAt)).toBe(true);
    expect(isPostExpired(expiresAt, after(T0, 24 * HOUR_MS + 1))).toBe(true);
  });

  it('keeps a post alive for the whole day it was written in', () => {
    const created = at(T0);
    const expiresAt = postExpiresAt(created, 24);

    expect(isPostExpired(expiresAt, after(T0, 23 * HOUR_MS))).toBe(false);
    expect(isPostExpired(expiresAt, after(T0, 24 * HOUR_MS))).toBe(true);
  });
});

/* -------------------------------------------------------------------------- */
/* The feed                                                                    */
/* -------------------------------------------------------------------------- */

describe('visiblePosts', () => {
  const post = (
    id: string,
    createdAt: string,
    expiresAt: string,
    extra: Partial<FeedCandidate> = {},
  ): FeedCandidate => ({
    id,
    createdAt: at(createdAt),
    expiresAt: at(expiresAt),
    authorId: `user-${id}`,
    ...extra,
  });

  it('returns nothing for an empty feed', () => {
    expect(visiblePosts([], at(T0))).toEqual([]);
  });

  it('orders the feed newest first', () => {
    const posts = [
      post('old', '2024-05-01T09:00:00.000Z', '2024-05-02T09:00:00.000Z'),
      post('new', '2024-05-01T11:30:00.000Z', '2024-05-02T11:30:00.000Z'),
      post('middle', '2024-05-01T10:15:00.000Z', '2024-05-02T10:15:00.000Z'),
    ];

    expect(visiblePosts(posts, at(T0)).map((p) => p.id)).toEqual(['new', 'middle', 'old']);
  });

  it('drops a post the moment it has expired', () => {
    const posts = [
      post('live', '2024-05-01T11:30:00.000Z', '2024-05-02T11:30:00.000Z'),
      post('stale', '2024-04-30T11:30:00.000Z', '2024-05-01T11:30:00.000Z'),
    ];

    expect(visiblePosts(posts, at(T0)).map((p) => p.id)).toEqual(['live']);
  });

  it('keeps a post that expires in the future but not one that expired a second ago', () => {
    const expiringNow = post('edge', '2024-05-01T12:00:00.000Z', '2024-05-01T12:00:00.000Z');
    const stillLive = post('live', '2024-05-01T11:59:59.000Z', '2024-05-01T12:00:00.001Z');

    expect(visiblePosts([expiringNow, stillLive], at(T0)).map((p) => p.id)).toEqual(['live']);
  });

  it('drops a deleted post', () => {
    const posts = [
      post('kept', '2024-05-01T11:30:00.000Z', '2024-05-02T11:30:00.000Z'),
      post('deleted', '2024-05-01T11:00:00.000Z', '2024-05-02T11:00:00.000Z', {
        deletedAt: at('2024-05-01T11:45:00.000Z'),
      }),
    ];

    expect(visiblePosts(posts, at(T0)).map((p) => p.id)).toEqual(['kept']);
  });

  it('keeps a post whose deletedAt is null', () => {
    const posts = [
      post('kept', '2024-05-01T11:30:00.000Z', '2024-05-02T11:30:00.000Z', {
        deletedAt: null,
      }),
    ];

    expect(visiblePosts(posts, at(T0)).map((p) => p.id)).toEqual(['kept']);
  });

  it('is finite and keeps the newest posts when it is capped', () => {
    const posts = Array.from({ length: 10 }, (_, index) =>
      post(
        `post-${index}`,
        new Date(new Date(T0).getTime() - index * 60_000).toISOString(),
        '2024-05-02T12:00:00.000Z',
      ),
    );

    const visible = visiblePosts(posts, at(T0), 3);

    expect(visible).toHaveLength(3);
    expect(visible.map((p) => p.id)).toEqual(['post-0', 'post-1', 'post-2']);
  });

  it('has a default cap of fifty posts', () => {
    const posts = Array.from({ length: 60 }, (_, index) =>
      post(
        `post-${index}`,
        new Date(new Date(T0).getTime() - index * 60_000).toISOString(),
        '2024-05-02T12:00:00.000Z',
      ),
    );

    expect(visiblePosts(posts, at(T0))).toHaveLength(50);
  });

  it('returns nothing when the cap is zero', () => {
    const posts = [post('one', T0, '2024-05-02T12:00:00.000Z')];

    expect(visiblePosts(posts, at(T0), 0)).toEqual([]);
  });

  it('does not reorder the array it was given', () => {
    const posts = [
      post('old', '2024-05-01T09:00:00.000Z', '2024-05-02T09:00:00.000Z'),
      post('new', '2024-05-01T11:30:00.000Z', '2024-05-02T11:30:00.000Z'),
    ];

    visiblePosts(posts, at(T0));

    expect(posts.map((p) => p.id)).toEqual(['old', 'new']);
  });

  it('keeps the extra fields of a post', () => {
    const posts = [post('one', T0, '2024-05-02T12:00:00.000Z')];

    expect(visiblePosts(posts, at(T0))[0]).toEqual(posts[0]);
  });

  it('ends the feed with a line that says the feed is over', () => {
    expect(FEED_END_LINE.replace(/\u2019/g, "'")).toBe("that's everything for today");
    expect(FEED_END_LINE.toLowerCase()).toContain('everything for today');
  });
});

/* -------------------------------------------------------------------------- */
/* Membership and seats                                                        */
/* -------------------------------------------------------------------------- */

describe('membership and seats', () => {
  const member = (overrides: Partial<MembershipView> = {}): MembershipView => ({
    userId: 'user-1',
    role: 'member',
    status: 'active',
    joinedAt: at(T0),
    ...overrides,
  });

  it('holds the seat for 24 hours after leaving', () => {
    const leftAt = at(T0);

    expect(seatHeldUntil(leftAt, 24).getTime()).toBe(leftAt.getTime() + 24 * HOUR_MS);
    expect(seatHeldUntil(leftAt, 24).toISOString()).toBe('2024-05-02T12:00:00.000Z');
  });

  it('lets a member who left come back while the seat is held', () => {
    const membership = member({
      status: 'left',
      leftAt: at(T0),
      seatHeldUntil: seatHeldUntil(at(T0), 24),
    });

    expect(canRejoin(membership, at(T0))).toBe(true);
    expect(canRejoin(membership, after(T0, 23 * HOUR_MS))).toBe(true);
  });

  it('does not let a member come back once the seat hold has run out', () => {
    const membership = member({
      status: 'left',
      leftAt: at(T0),
      seatHeldUntil: at(T0),
    });

    expect(canRejoin(membership, after(T0, 25 * HOUR_MS))).toBe(false);
  });

  it('treats the last millisecond of the hold as the last chance', () => {
    const membership = member({
      status: 'left',
      leftAt: at(T0),
      seatHeldUntil: at(T0),
    });

    expect(canRejoin(membership, before(T0, 1))).toBe(true);
    expect(canRejoin(membership, at(T0))).toBe(false);
  });

  it('does not let a removed member come back, not even inside the old hold', () => {
    const membership = member({
      status: 'removed',
      leftAt: at(T0),
      removedAt: at(T0),
      seatHeldUntil: after(T0, 24 * HOUR_MS),
    });

    expect(canRejoin(membership, at(T0))).toBe(false);
    expect(canRejoin(membership, after(T0, HOUR_MS))).toBe(false);
    expect(canRejoin(membership, after(T0, 23 * HOUR_MS))).toBe(false);
  });

  it('does not let an active member "rejoin" a circle they are already in', () => {
    expect(canRejoin(member({ status: 'active' }), at(T0))).toBe(false);
  });

  it('does not let a member rejoin when no seat hold was recorded', () => {
    const membership = member({ status: 'left', leftAt: at(T0), seatHeldUntil: null });

    expect(canRejoin(membership, at(T0))).toBe(false);
    expect(canRejoin(member({ status: 'left' }), at(T0))).toBe(false);
  });

  it('says a removal is final and frees the seat at once', () => {
    const removed = member({ status: 'removed', removedAt: at(T0) });
    const left = member({ status: 'left', leftAt: at(T0) });
    const active = member({ status: 'active' });

    expect(canRejoinAfterRemoval(removed)).toBe(false);
    expect(canRejoinAfterRemoval(left)).toBe(true);
    expect(canRejoinAfterRemoval(active)).toBe(true);
  });
});

/* -------------------------------------------------------------------------- */
/* Succession                                                                  */
/* -------------------------------------------------------------------------- */

describe('succession', () => {
  const candidate = (
    userId: string,
    joinedAt: string,
    lastActiveAt?: string | null,
  ): SuccessionCandidate => ({
    userId,
    joinedAt: at(joinedAt),
    lastActiveAt: lastActiveAt ? at(lastActiveAt) : null,
  });

  it('offers the circle to the longest-standing member', () => {
    const members = [
      candidate('user-b', '2024-04-20T12:00:00.000Z', '2024-05-01T09:00:00.000Z'),
      candidate('user-a', '2024-04-01T12:00:00.000Z', '2024-05-01T09:00:00.000Z'),
    ];

    expect(chooseSuccessionCandidate(members, at(T0))?.userId).toBe('user-a');
  });

  it('skips a member who has been quiet for more than seven days', () => {
    const members = [
      candidate('user-a', '2024-04-01T12:00:00.000Z', '2024-04-20T12:00:00.000Z'),
      candidate('user-b', '2024-04-15T12:00:00.000Z', '2024-05-01T09:00:00.000Z'),
    ];

    expect(chooseSuccessionCandidate(members, at(T0))?.userId).toBe('user-b');
  });

  it('keeps a member who was active exactly seven days ago', () => {
    const members = [
      candidate('user-a', '2024-04-01T12:00:00.000Z', '2024-04-24T12:00:00.000Z'),
      candidate('user-b', '2024-04-15T12:00:00.000Z', '2024-05-01T09:00:00.000Z'),
    ];

    expect(chooseSuccessionCandidate(members, at(T0))?.userId).toBe('user-a');
  });

  it('treats a member without a recorded activity as still eligible', () => {
    const members = [
      candidate('user-a', '2024-04-01T12:00:00.000Z', null),
      candidate('user-b', '2024-04-15T12:00:00.000Z', '2024-05-01T09:00:00.000Z'),
    ];

    expect(chooseSuccessionCandidate(members, at(T0))?.userId).toBe('user-a');
  });

  it('honours a different activity window when it is given', () => {
    const members = [
      candidate('user-a', '2024-04-01T12:00:00.000Z', '2024-04-20T12:00:00.000Z'),
      candidate('user-b', '2024-04-15T12:00:00.000Z', '2024-05-01T09:00:00.000Z'),
    ];

    expect(chooseSuccessionCandidate(members, at(T0), 30)?.userId).toBe('user-a');
  });

  it('breaks a tie on joinedAt by the user id, so the answer never wobbles', () => {
    const members = [
      candidate('user-b', '2024-04-01T12:00:00.000Z', '2024-05-01T09:00:00.000Z'),
      candidate('user-a', '2024-04-01T12:00:00.000Z', '2024-05-01T09:00:00.000Z'),
    ];

    expect(chooseSuccessionCandidate(members, at(T0))?.userId).toBe('user-a');
    expect(chooseSuccessionCandidate([...members].reverse(), at(T0))?.userId).toBe('user-a');
  });

  it('returns nobody when there is nobody to offer it to', () => {
    expect(chooseSuccessionCandidate([], at(T0))).toBeNull();
  });

  it('returns nobody when every member has been quiet for too long', () => {
    const members = [
      candidate('user-a', '2024-01-01T12:00:00.000Z', '2024-01-02T12:00:00.000Z'),
    ];

    expect(chooseSuccessionCandidate(members, at(T0))).toBeNull();
  });

  it('does not reorder the array of candidates it was given', () => {
    const members = [
      candidate('user-b', '2024-04-20T12:00:00.000Z', '2024-05-01T09:00:00.000Z'),
      candidate('user-a', '2024-04-01T12:00:00.000Z', '2024-05-01T09:00:00.000Z'),
    ];

    chooseSuccessionCandidate(members, at(T0));

    expect(members.map((m) => m.userId)).toEqual(['user-b', 'user-a']);
  });

  it('closes a circle with fewer than two members', () => {
    expect(circleIsTooSmall(0)).toBe(true);
    expect(circleIsTooSmall(1)).toBe(true);
    expect(circleIsTooSmall(2)).toBe(false);
    expect(circleIsTooSmall(5)).toBe(false);
  });

  it('knows when the succession ladder is exhausted', () => {
    expect(ladderExhausted(null)).toBe(true);
    expect(ladderExhausted({ status: 'expired' })).toBe(true);
    expect(ladderExhausted({ status: 'declined' })).toBe(true);
    expect(ladderExhausted({ status: 'withdrawn' })).toBe(true);
    expect(ladderExhausted({ status: 'rejected' })).toBe(true);
    expect(ladderExhausted({ status: 'pending' })).toBe(false);
    expect(ladderExhausted({ status: 'accepted' })).toBe(false);
  });
});

/* -------------------------------------------------------------------------- */
/* Dissolution                                                                 */
/* -------------------------------------------------------------------------- */

describe('dissolution', () => {
  it('warns a circle that has been quiet for five days', () => {
    expect(shouldWarnAboutDissolution(at(T0), after(T0, 5 * 24 * HOUR_MS), 120)).toBe(true);
  });

  it('does not warn a circle that was active yesterday', () => {
    expect(shouldWarnAboutDissolution(at(T0), after(T0, 24 * HOUR_MS), 120)).toBe(false);
  });

  it('warns exactly at the warning hour', () => {
    expect(shouldWarnAboutDissolution(at(T0), after(T0, 120 * HOUR_MS), 120)).toBe(true);
    expect(shouldWarnAboutDissolution(at(T0), after(T0, 120 * HOUR_MS - 1), 120)).toBe(false);
  });

  it('dissolves a circle that has been quiet for seven days', () => {
    expect(shouldDissolve(at(T0), after(T0, 7 * 24 * HOUR_MS), 168)).toBe(true);
  });

  it('does not dissolve a circle that was active six days ago', () => {
    expect(shouldDissolve(at(T0), after(T0, 6 * 24 * HOUR_MS), 168)).toBe(false);
  });

  it('dissolves exactly at the inactivity hour', () => {
    expect(shouldDissolve(at(T0), after(T0, 168 * HOUR_MS), 168)).toBe(true);
    expect(shouldDissolve(at(T0), after(T0, 168 * HOUR_MS - 1), 168)).toBe(false);
  });
});

/* -------------------------------------------------------------------------- */
/* The one daily push                                                          */
/* -------------------------------------------------------------------------- */

describe('the one daily push', () => {
  it('jitters the minute inside the disclosed window', () => {
    expect(dailyPushMinute(18, 15, 0)).toBe(0);
    expect(dailyPushMinute(18, 15, 5)).toBe(5);
    expect(dailyPushMinute(18, 15, 16)).toBe(0);
    expect(dailyPushMinute(18, 15, 100)).toBe(4);
  });

  it('never jitters outside the window, whatever the seed', () => {
    for (let seed = -50; seed <= 50; seed += 1) {
      const minute = dailyPushMinute(18, 15, seed);

      expect(Number.isInteger(minute)).toBe(true);
      expect(minute).toBeGreaterThanOrEqual(0);
      expect(minute).toBeLessThanOrEqual(15);
    }
  });

  it('sends at the top of the hour when there is no window to jitter in', () => {
    expect(dailyPushMinute(18, 0, 7)).toBe(0);
    expect(dailyPushMinute(18, -5, 7)).toBe(0);
  });

  it('discloses a coarse local time', () => {
    expect(coarsePushTime(18)).toBe('18:00');
    expect(coarsePushTime(0)).toBe('00:00');
    expect(coarsePushTime(9)).toBe('09:00');
  });

  it('normalises an hour that is out of range', () => {
    expect(coarsePushTime(24)).toBe('00:00');
    expect(coarsePushTime(25)).toBe('01:00');
    expect(coarsePushTime(-1)).toBe('23:00');
  });
});

/* -------------------------------------------------------------------------- */
/* Hardening: IPs, rate limits, the bot check, the terms version               */
/* -------------------------------------------------------------------------- */

describe('hashIp', () => {
  it('hashes an address so no log line holds a plain IP', () => {
    const hash = hashIp('203.0.113.7');

    expect(hash).toMatch(/^[0-9a-f]{64}$/);
    expect(hash).not.toContain('203.0.113.7');
  });

  it('is deterministic and separates different addresses', () => {
    expect(hashIp('203.0.113.7')).toBe(hashIp('203.0.113.7'));
    expect(hashIp('203.0.113.7')).not.toBe(hashIp('203.0.113.8'));
  });
});

describe('rateLimit', () => {
  const now = at(T0);

  it('lets the first request through and counts it', () => {
    const decision = rateLimit([], 3, 60_000, now);

    expect(decision.allowed).toBe(true);
    expect(decision.remaining).toBe(2);
    expect(decision.retryAfterSeconds).toBe(0);
  });

  it('blocks once the limit is reached', () => {
    const hits = [now.getTime() - 1_000, now.getTime() - 2_000, now.getTime() - 3_000];
    const decision = rateLimit(hits, 3, 60_000, now);

    expect(decision.allowed).toBe(false);
    expect(decision.remaining).toBe(0);
    expect(decision.retryAfterSeconds).toBe(57);
  });

  it('forgets the hits that fell out of the window', () => {
    const hits = [now.getTime() - 120_000];
    const decision = rateLimit(hits, 1, 60_000, now);

    expect(decision.allowed).toBe(true);
    expect(decision.remaining).toBe(0);
  });

  it('always says how long to wait, and at least one second', () => {
    const hits = [now.getTime() - 59_999];
    const decision = rateLimit(hits, 1, 60_000, now);

    expect(decision.allowed).toBe(false);
    expect(decision.retryAfterSeconds).toBeGreaterThanOrEqual(1);
  });
});

describe('passesBotCheck', () => {
  it('lets a human through after a second and a half', () => {
    expect(passesBotCheck(at(T0), after(T0, 1500))).toBe(true);
    expect(passesBotCheck(at(T0), after(T0, 5000))).toBe(true);
  });

  it('stops a script that fires the whole flow in milliseconds', () => {
    expect(passesBotCheck(at(T0), after(T0, 10))).toBe(false);
    expect(passesBotCheck(at(T0), after(T0, 1499))).toBe(false);
  });

  it('honours a different minimum age', () => {
    expect(passesBotCheck(at(T0), after(T0, 5_000), 10_000)).toBe(false);
    expect(passesBotCheck(at(T0), after(T0, 10_000), 10_000)).toBe(true);
  });
});

describe('the terms version and the age confirmation', () => {
  it('publishes the terms version that is recorded on the account', () => {
    expect(typeof CURRENT_TERMS_VERSION).toBe('string');
    expect(CURRENT_TERMS_VERSION.length).toBeGreaterThan(0);
    expect(CURRENT_TERMS_VERSION).toMatch(/terms/);
  });

  it('records the age confirmation as a timestamp, never a date of birth', () => {
    const recorded = ageConfirmationRecordedAt(at(T0));

    expect(recorded).toBeInstanceOf(Date);
    expect(recorded.toISOString()).toBe(T0);
  });

  it('copies the moment so the record cannot be moved afterwards', () => {
    const now = at(T0);
    const recorded = ageConfirmationRecordedAt(now);

    recorded.setUTCFullYear(1999);

    expect(now.toISOString()).toBe(T0);
  });
});
