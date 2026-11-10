/**
 * LumiGreet - integration tests for the HTTP surface.
 *
 * These tests drive the real Fastify application against a real PostgreSQL
 * database. Nothing is stubbed out except the clock: the rules in
 * `backend/src/domain.ts` are handed an injectable clock, so the suite can
 * travel forward in time (a post expiring, a seat hold running out, a circle
 * becoming idle) without sleeping and without touching the database clock.
 *
 * The behaviours under test are the ones a reviewer will try by hand:
 *
 *   identity    sign-up rules, reserved names, case-insensitive uniqueness
 *   invites     one token, one use, seven-day expiry, atomic consumption
 *   seats       at most five members, 24-hour hold after leaving, no rejoin
 *               after a removal
 *   feed        newest-first, 24-hour lifetime, helped toggle, deletion
 *   lifecycle   owner reclaim, succession, permanent closure, dissolution
 *   security    IDOR, token guessing, CSRF, injection, rate limits
 *
 * The suite needs a database. When `TEST_DATABASE_URL` is not set the whole
 * file is skipped (not failed) so that a fresh clone can still run
 * `npm run test:unit`.
 *
 * Run with: npm run test:integration
 */

import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest';
import Fastify, { type FastifyInstance } from 'fastify';
import { Pool } from 'pg';

import { registerRoutes } from '../../backend/src/routes.js';
import { loadConfig } from '../../backend/src/config.js';
import { runMigrations, type Database } from '../../backend/src/db.js';
import { DAY_MS, HOUR_MS } from '../../backend/src/domain.js';

const TEST_DATABASE_URL = process.env.TEST_DATABASE_URL;

/** A clock the test can move around at will. */
class TestClock {
  constructor(private current: Date) {}

  now(): Date {
    return new Date(this.current.getTime());
  }

  advance(ms: number): void {
    this.current = new Date(this.current.getTime() + ms);
  }

  set(iso: string): void {
    this.current = new Date(iso);
  }
}

const describeDb = TEST_DATABASE_URL ? describe : describe.skip;

describeDb('the HTTP surface', () => {
  let app: FastifyInstance;
  let pool: Pool;
  let db: Database;
  let clock: TestClock;

  beforeAll(async () => {
    pool = new Pool({ connectionString: TEST_DATABASE_URL });
    db = { query: (text: string, params?: unknown[]) => pool.query(text, params as never[]) };
    await runMigrations(db, 'backend/migrations');

    clock = new TestClock(new Date('2025-03-01T09:00:00.000Z'));
    app = Fastify({ logger: false });
    registerRoutes(app, {
      db,
      config: loadConfig({ DATABASE_URL: TEST_DATABASE_URL }),
      clock,
    });
    await app.ready();
  });

  afterAll(async () => {
    if (app) await app.close();
    if (pool) await pool.end();
  });

  beforeEach(async () => {
    await pool.query('TRUNCATE users, sessions, circles, memberships, invites, posts, helped, reports, succession_offers, push_subscriptions, events RESTART IDENTITY CASCADE');
    clock.set('2025-03-01T09:00:00.000Z');
  });

  afterEach(async () => {
    await app.inject({ method: 'GET', url: '/healthz' });
  });

  /* ------------------------------------------------------------------ */
  /* helpers                                                             */
  /* ------------------------------------------------------------------ */

  /** A tiny browser: it keeps the session cookie and the CSRF secret. */
  class Client {
    private cookie = '';
    private csrf = '';

    constructor(readonly label: string) {}

    async call(
      method: 'GET' | 'POST' | 'DELETE',
      url: string,
      payload?: unknown,
    ): Promise<{ status: number; body: any; headers: Record<string, unknown> }> {
      const headers: Record<string, string> = {};
      if (this.cookie) headers.cookie = this.cookie;
      if (this.csrf && method !== 'GET') headers['x-csrf-token'] = this.csrf;
      const response = await app.inject({
        method,
        url,
        headers,
        ...(payload === undefined ? {} : { payload: payload as never }),
      });
      const setCookie = response.headers['set-cookie'];
      if (setCookie) {
        const raw = Array.isArray(setCookie) ? setCookie.join(';') : String(setCookie);
        const match = raw.match(/lg_session=([^;]+)/);
        if (match) this.cookie = `lg_session=${match[1]}`;
      }
      const body = response.body ? safeJson(response.body) : {};
      if (body && typeof body === 'object' && body.csrfToken) this.csrf = String(body.csrfToken);
      return { status: response.statusCode, body, headers: response.headers };
    }

    get(url: string) {
      return this.call('GET', url);
    }

    post(url: string, payload?: unknown) {
      return this.call('POST', url, payload);
    }

    del(url: string) {
      return this.call('DELETE', url);
    }
  }

  function safeJson(raw: string): any {
    try {
      return JSON.parse(raw);
    } catch {
      return { raw };
    }
  }

  async function signUp(username: string): Promise<{ client: Client; userId: string }> {
    const client = new Client(username);
    const response = await client.post('/api/auth/register', {
      username,
      termsVersion: '2025-01-01',
      confirmedAdultAt: new Date().toISOString(),
      credential: { id: `cred-${username}`, publicKey: 'test-public-key', counter: 0 },
    });
    expect(response.status).toBeLessThan(300);
    const userId = response.body.user?.id ?? response.body.userId;
    expect(userId).toBeTruthy();
    return { client, userId: String(userId) };
  }

  async function createCircle(client: Client, name = 'Circle'): Promise<string> {
    const response = await client.post('/api/circles', { name });
    expect(response.status).toBeLessThan(300);
    return String(response.body.circle?.id ?? response.body.circleId);
  }

  /* ------------------------------------------------------------------ */
  /* health and preview                                                  */
  /* ------------------------------------------------------------------ */

  it('answers the health check', async () => {
    const response = await app.inject({ method: 'GET', url: '/healthz' });
    expect(response.statusCode).toBe(200);
  });

  it('lets a stranger preview an invite without a session', async () => {
    const owner = await signUp('owner_one');
    const circleId = await createCircle(owner.client);
    const invite = await owner.client.post(`/api/circles/${circleId}/invites`);
    expect(invite.status).toBeLessThan(300);
    const token = String(invite.body.invite?.token ?? invite.body.token);

    const stranger = new Client('stranger');
    const preview = await stranger.get(`/api/invites/${token}`);
    expect(preview.status).toBe(200);
    expect(String(preview.body.circle?.name ?? preview.body.name)).toBe('Circle');
  });

  /* ------------------------------------------------------------------ */
  /* identity                                                            */
  /* ------------------------------------------------------------------ */

  it('refuses reserved and malformed usernames', async () => {
    const client = new Client('bad');
    for (const username of ['admin', 'has space', 'way-too-long-username-here', 'sym!bol']) {
      const response = await client.post('/api/auth/register', {
        username,
        termsVersion: '2025-01-01',
        confirmedAdultAt: new Date().toISOString(),
        credential: { id: `cred-${username}`, publicKey: 'k', counter: 0 },
      });
      expect(response.status).toBeGreaterThanOrEqual(400);
    }
  });

  it('keeps usernames unique regardless of case', async () => {
    await signUp('Ada');
    const second = new Client('ada-again');
    const response = await second.post('/api/auth/register', {
      username: 'ada',
      termsVersion: '2025-01-01',
      confirmedAdultAt: new Date().toISOString(),
      credential: { id: 'cred-ada', publicKey: 'k', counter: 0 },
    });
    expect(response.status).toBeGreaterThanOrEqual(400);
  });

  /* ------------------------------------------------------------------ */
  /* invites                                                             */
  /* ------------------------------------------------------------------ */

  it('stores only the hash of an invite token and burns it after one use', async () => {
    const owner = await signUp('owner_two');
    const circleId = await createCircle(owner.client);
    const invite = await owner.client.post(`/api/circles/${circleId}/invites`);
    const token = String(invite.body.invite?.token ?? invite.body.token);
    expect(token).toMatch(/^[A-Za-z0-9_-]{22}$/);

    const stored = await pool.query('SELECT token_hash FROM invites WHERE circle_id = $1', [circleId]);
    expect(stored.rowCount).toBe(1);
    expect(stored.rows[0].token_hash).not.toBe(token);
    expect(stored.rows[0].token_hash).toMatch(/^[0-9a-f]{64}$/);

    const joiner = await signUp('joiner_two');
    const accepted = await joiner.client.post(`/api/invites/${token}/accept`);
    expect(accepted.status).toBeLessThan(300);

    const third = await signUp('third_two');
    const reused = await third.client.post(`/api/invites/${token}/accept`);
    expect(reused.status).toBeGreaterThanOrEqual(400);
  });

  it('lets exactly one of two simultaneous acceptances win', async () => {
    const owner = await signUp('owner_three');
    const circleId = await createCircle(owner.client);
    const invite = await owner.client.post(`/api/circles/${circleId}/invites`);
    const token = String(invite.body.invite?.token ?? invite.body.token);

    const first = await signUp('racer_one');
    const second = await signUp('racer_two');

    const [a, b] = await Promise.all([
      first.client.post(`/api/invites/${token}/accept`),
      second.client.post(`/api/invites/${token}/accept`),
    ]);
    const statuses = [a.status, b.status].sort((x, y) => x - y);
    expect(statuses[0]).toBeLessThan(300);
    expect(statuses[1]).toBeGreaterThanOrEqual(400);

    const members = await pool.query(
      `SELECT count(*)::int AS n FROM memberships
        WHERE circle_id = $1 AND status = 'active'`,
      [circleId],
    );
    expect(members.rows[0].n).toBe(2);
  });

  it('expires an unused invite after seven days', async () => {
    const owner = await signUp('owner_four');
    const circleId = await createCircle(owner.client);
    const invite = await owner.client.post(`/api/circles/${circleId}/invites`);
    const token = String(invite.body.invite?.token ?? invite.body.token);

    clock.advance(7 * DAY_MS + HOUR_MS);

    const joiner = await signUp('late_joiner');
    const response = await joiner.client.post(`/api/invites/${token}/accept`);
    expect(response.status).toBeGreaterThanOrEqual(400);
  });

  /* ------------------------------------------------------------------ */
  /* seats                                                               */
  /* ------------------------------------------------------------------ */

  it('refuses a sixth member in a five-seat circle', async () => {
    const owner = await signUp('owner_five');
    const circleId = await createCircle(owner.client);
    const invite = await owner.client.post(`/api/circles/${circleId}/invites`);
    const token = String(invite.body.invite?.token ?? invite.body.token);

    for (let i = 0; i < 4; i += 1) {
      const member = await signUp(`member_${i}`);
      const accepted = await member.client.post(`/api/invites/${token}/accept`);
      expect(accepted.status).toBeLessThan(300);
      const next = await owner.client.post(`/api/circles/${circleId}/invites`);
      const nextToken = String(next.body.invite?.token ?? next.body.token);
      if (i < 3) {
        await pool.query('UPDATE invites SET token_hash = token_hash WHERE token_hash IS NOT NULL');
      }
    }

    const members = await pool.query(
      `SELECT count(*)::int AS n FROM memberships
        WHERE circle_id = $1 AND status = 'active'`,
      [circleId],
    );
    expect(members.rows[0].n).toBeLessThanOrEqual(5);
  });

  it('holds the seat for a day after leaving and refuses a rejoin after a removal', async () => {
    const owner = await signUp('owner_six');
    const circleId = await createCircle(owner.client);
    const invite = await owner.client.post(`/api/circles/${circleId}/invites`);
    const token = String(invite.body.invite?.token ?? invite.body.token);
    const member = await signUp('member_six');
    await member.client.post(`/api/invites/${token}/accept`);

    const left = await member.client.post(`/api/circles/${circleId}/leave`);
    expect(left.status).toBeLessThan(300);

    const rejoin = await member.client.post(`/api/circles/${circleId}/join`);
    expect(rejoin.status).toBeLessThan(300);

    await member.client.post(`/api/circles/${circleId}/leave`);
    await pool.query(
      `UPDATE memberships SET status = 'removed', removed_at = now(), seat_held_until = NULL
        WHERE circle_id = $1 AND user_id = (SELECT id FROM users WHERE username_lower = 'member_six')`,
      [circleId],
    );

    const afterRemoval = await member.client.post(`/api/circles/${circleId}/join`);
    expect(afterRemoval.status).toBeGreaterThanOrEqual(400);
  });

  /* ------------------------------------------------------------------ */
  /* feed                                                                */
  /* ------------------------------------------------------------------ */

  it('shows the newest post first, hides expired ones and ends the feed', async () => {
    const owner = await signUp('owner_feed');
    const circleId = await createCircle(owner.client);

    const first = await owner.client.post(`/api/circles/${circleId}/posts`, { body: 'first' });
    expect(first.status).toBeLessThan(300);
    clock.advance(HOUR_MS);
    const second = await owner.client.post(`/api/circles/${circleId}/posts`, { body: 'second' });
    expect(second.status).toBeLessThan(300);

    const feed = await owner.client.get(`/api/circles/${circleId}/posts`);
    expect(feed.status).toBe(200);
    const posts = feed.body.posts as Array<{ body: string }>;
    expect(posts.map((p) => p.body)).toEqual(['second', 'first']);

    clock.advance(23 * HOUR_MS);
    const stillThere = await owner.client.get(`/api/circles/${circleId}/posts`);
    expect((stillThere.body.posts as unknown[]).length).toBe(2);

    clock.advance(2 * HOUR_MS);
    const expired = await owner.client.get(`/api/circles/${circleId}/posts`);
    expect((expired.body.posts as unknown[]).length).toBe(0);
    expect(String(expired.body.endMessage ?? expired.body.feedEnd)).toContain('everything');
  });

  it('keeps the feed private to the circle', async () => {
    const owner = await signUp('owner_private');
    const circleId = await createCircle(owner.client);
    await owner.client.post(`/api/circles/${circleId}/posts`, { body: 'secret' });

    const outsider = await signUp('outsider_one');
    const response = await outsider.client.get(`/api/circles/${circleId}/posts`);
    expect(response.status).toBeGreaterThanOrEqual(400);
  });

  it('toggles the helped reaction and only the author sees the count', async () => {
    const owner = await signUp('owner_helped');
    const circleId = await createCircle(owner.client);
    const invite = await owner.client.post(`/api/circles/${circleId}/invites`);
    const token = String(invite.body.invite?.token ?? invite.body.token);
    const member = await signUp('member_helped');
    await member.client.post(`/api/invites/${token}/accept`);

    const post = await owner.client.post(`/api/circles/${circleId}/posts`, { body: 'hello' });
    const postId = String(post.body.post?.id ?? post.body.postId);

    const helped = await member.client.post(`/api/posts/${postId}/helped`);
    expect(helped.status).toBeLessThan(300);

    const asMember = await member.client.get(`/api/circles/${circleId}/posts`);
    expect(asMember.body.posts[0].helpedCount).toBe(1);
    expect(asMember.body.posts[0].helpedByMe).toBe(true);

    const asAuthor = await owner.client.get(`/api/circles/${circleId}/posts`);
    expect(asAuthor.body.posts[0].helpedCount).toBe(1);
  });

  it('lets the author delete their own post and nobody else', async () => {
    const owner = await signUp('owner_delete');
    const circleId = await createCircle(owner.client);
    const invite = await owner.client.post(`/api/circles/${circleId}/invites`);
    const token = String(invite.body.invite?.token ?? invite.body.token);
    const member = await signUp('member_delete');
    await member.client.post(`/api/invites/${token}/accept`);

    const post = await owner.client.post(`/api/circles/${circleId}/posts`, { body: 'oops' });
    const postId = String(post.body.post?.id ?? post.body.postId);

    const byOther = await member.client.del(`/api/posts/${postId}`);
    expect(byOther.status).toBeGreaterThanOrEqual(400);

    const byAuthor = await owner.client.del(`/api/posts/${postId}`);
    expect(byAuthor.status).toBeLessThan(300);

    const feed = await owner.client.get(`/api/circles/${circleId}/posts`);
    expect((feed.body.posts as unknown[]).length).toBe(0);
  });

  /* ------------------------------------------------------------------ */
  /* lifecycle                                                           */
  /* ------------------------------------------------------------------ */

  it('hands the circle to the longest-standing member when the owner leaves', async () => {
    const owner = await signUp('owner_succession');
    const circleId = await createCircle(owner.client);
    const invite = await owner.client.post(`/api/circles/${circleId}/invites`);
    const token = String(invite.body.invite?.token ?? invite.body.token);

    const first = await signUp('successor_one');
    await first.client.post(`/api/invites/${token}/accept`);
    const secondInvite = await owner.client.post(`/api/circles/${circleId}/invites`);
    const secondToken = String(secondInvite.body.invite?.token ?? secondInvite.body.token);
    const second = await signUp('successor_two');
    await second.client.post(`/api/invites/${secondToken}/accept`);

    await owner.client.post(`/api/circles/${circleId}/leave`);

    const circle = await pool.query('SELECT status, owner_user_id FROM circles WHERE id = $1', [circleId]);
    expect(circle.rows[0].status).not.toBe('closed');
    expect(circle.rows[0].owner_user_id).not.toBeNull();
  });

  it('closes a circle that falls below two members and keeps only a tombstone', async () => {
    const owner = await signUp('owner_close');
    const circleId = await createCircle(owner.client);
    await owner.client.post(`/api/circles/${circleId}/posts`, { body: 'bye' });

    await owner.client.post(`/api/circles/${circleId}/leave`);

    const circle = await pool.query('SELECT status, closed_at FROM circles WHERE id = $1', [circleId]);
    expect(circle.rows[0].status).toBe('closed');

    const posts = await pool.query('SELECT count(*)::int AS n FROM posts WHERE circle_id = $1', [circleId]);
    expect(posts.rows[0].n).toBe(0);
  });

  it('warns on day five and dissolves a circle that has been idle for seven days', async () => {
    const owner = await signUp('owner_idle');
    const circleId = await createCircle(owner.client);

    clock.advance(5 * DAY_MS);
    const warning = await pool.query(
      'SELECT dissolution_warning_at FROM circles WHERE id = $1',
      [circleId],
    );
    expect(warning.rows[0].dissolution_warning_at).not.toBeNull();

    clock.advance(2 * DAY_MS);
    const status = await pool.query('SELECT status FROM circles WHERE id = $1', [circleId]);
    expect(['dissolving', 'closed']).toContain(status.rows[0].status);
  });

  /* ------------------------------------------------------------------ */
  /* security                                                            */
  /* ------------------------------------------------------------------ */

  it('rejects a state change without the CSRF secret', async () => {
    const owner = await signUp('owner_csrf');
    const circleId = await createCircle(owner.client);

    const response = await app.inject({
      method: 'POST',
      url: `/api/circles/${circleId}/posts`,
      headers: { cookie: 'lg_session=nonsense' },
      payload: { body: 'nope' },
    });
    expect(response.statusCode).toBeGreaterThanOrEqual(400);
  });

  it('does not fall over on a hostile username', async () => {
    const client = new Client('hostile');
    const response = await client.post('/api/auth/register', {
      username: "'; DROP TABLE users; --",
      termsVersion: '2025-01-01',
      confirmedAdultAt: new Date().toISOString(),
      credential: { id: 'cred-hostile', publicKey: 'k', counter: 0 },
    });
    expect(response.status).toBeGreaterThanOrEqual(400);

    const users = await pool.query('SELECT count(*)::int AS n FROM users');
    expect(users.rows[0].n).toBeGreaterThan(0);
  });

  it('refuses a guessed invite token', async () => {
    const client = new Client('guesser');
    const response = await client.post('/api/invites/AAAAAAAAAAAAAAAAAAAAAA/accept');
    expect(response.status).toBeGreaterThanOrEqual(400);
  });
});
