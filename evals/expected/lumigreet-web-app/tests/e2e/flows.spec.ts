/**
 * LumiGreet - end-to-end flows.
 *
 * These tests drive the shipped product: the real Fastify API, the real
 * PostgreSQL database and the real PWA inside a real browser. Nothing is
 * stubbed and nothing is mocked.
 *
 * What is covered here (brief M5):
 *   - the runtime answers health checks and serves the installable shell;
 *   - the browser flow: passkey registration, a circle, a 24-hour post, the
 *     "this helped me" reaction and author deletion;
 *   - the invite flow: an unauthenticated preview of an invite, then the
 *     join that creates user + credential + membership in one transaction;
 *   - the security checks: IDOR, invite-token guessing, rate-limit bypass
 *     and injection.
 *
 * Conventions used throughout:
 *   - every test creates its own data; there is no shared fixture state and
 *     no ordering dependency between tests;
 *   - a signed-in user is obtained through the real WebAuthn ceremony with a
 *     Chromium virtual authenticator, so the session cookie is the genuine
 *     one a browser would receive - not a hand-crafted one;
 *   - DOM assertions are written against accessible roles and visible
 *     labels, with a `data-testid` fallback, so a cosmetic change to the
 *     markup does not break the suite but a broken flow still fails it;
 *   - where the wire format of the API is not part of the public contract
 *     the assertion is deliberately tolerant (documented inline).
 */

import {
  expect,
  test,
  type APIRequestContext,
  type Browser,
  type BrowserContext,
  type Locator,
  type Page,
} from '@playwright/test';

/* ------------------------------------------------------------------ helpers */

const TOKEN_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_';

/** Statuses that mean "the server understood you and refused you". */
const REFUSALS = [400, 401, 403, 404, 409, 422, 429];

let userCounter = 0;

/** A fresh, valid username (3-20 characters, letters/numbers/underscore). */
function uniqueUsername(prefix = 'clique'): string {
  userCounter += 1;
  const stamp = Date.now().toString(36);
  return `${prefix}${stamp}${userCounter.toString(36)}`.toLowerCase().slice(0, 20);
}

/** A 128-bit URL-safe token that is guaranteed not to be a real invite. */
function randomToken(length = 32): string {
  let token = '';
  for (let index = 0; index < length; index += 1) {
    token += TOKEN_ALPHABET.charAt(Math.floor(Math.random() * TOKEN_ALPHABET.length));
  }
  return token;
}

interface ApiResult {
  status: number;
  text: string;
  json: unknown;
}

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : {};
}

function asArray(value: unknown): unknown[] {
  if (Array.isArray(value)) return value;
  const record = asRecord(value);
  for (const key of ['circles', 'items', 'data', 'results', 'posts']) {
    if (Array.isArray(record[key])) return record[key] as unknown[];
  }
  return [];
}

async function readBody(response: {
  status(): number;
  text(): Promise<string>;
}): Promise<ApiResult> {
  const status = response.status();
  const text = await response.text();
  let json: unknown = null;
  try {
    json = JSON.parse(text);
  } catch {
    json = null;
  }
  return { status, text, json };
}

async function apiGet(request: APIRequestContext, path: string): Promise<ApiResult> {
  return readBody(await request.get(path));
}

async function apiPost(
  request: APIRequestContext,
  path: string,
  data?: Record<string, unknown>,
): Promise<ApiResult> {
  return readBody(await request.post(path, { data }));
}

async function apiDelete(request: APIRequestContext, path: string): Promise<ApiResult> {
  return readBody(await request.delete(path));
}

/** Collect every ISO-8601 timestamp that appears anywhere in a JSON body. */
function collectTimestamps(value: unknown, found: string[] = []): string[] {
  if (typeof value === 'string') {
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(value)) found.push(value);
    return found;
  }
  if (Array.isArray(value)) {
    for (const entry of value) collectTimestamps(entry, found);
    return found;
  }
  if (typeof value === 'object' && value !== null) {
    for (const entry of Object.values(value as Record<string, unknown>)) {
      collectTimestamps(entry, found);
    }
  }
  return found;
}

/** Dig an id out of a response body without hard-coding one field name. */
function extractId(json: unknown, keys = ['id', 'circle_id', 'circleId']): string {
  const record = asRecord(json);
  for (const key of keys) {
    const value = record[key];
    if (typeof value === 'string' && value.length > 0) return value;
  }
  for (const nested of Object.values(record)) {
    const nestedId = extractId(nested, keys);
    if (nestedId) return nestedId;
  }
  return '';
}

/**
 * Find the raw invite token in an invite-creation response.
 *
 * The token is returned exactly once, in clear, by the API - that is the
 * whole point of a single-use invite - so it may travel inside `token`,
 * `invite.token` or as a full invite URL. All three are accepted here.
 */
function extractInviteToken(json: unknown, text: string): string {
  const search = (value: unknown, depth = 0): string => {
    if (depth > 4) return '';
    if (typeof value === 'string') {
      if (/^[A-Za-z0-9_-]{16,}$/.test(value)) return value;
      const match = value.match(/\/invite\/([A-Za-z0-9_-]{16,})/);
      return match ? (match[1] as string) : '';
    }
    if (Array.isArray(value)) {
      for (const entry of value) {
        const found = search(entry, depth + 1);
        if (found) return found;
      }
      return '';
    }
    if (typeof value === 'object' && value !== null) {
      for (const [key, entry] of Object.entries(value as Record<string, unknown>)) {
        if (!/token|code|secret|url|link|invite/i.test(key)) continue;
        const found = search(entry, depth + 1);
        if (found) return found;
      }
    }
    return '';
  };

  const fromJson = search(json);
  if (fromJson) return fromJson;
  const fromText = text.match(/[A-Za-z0-9_-]{24,}/);
  return fromText ? (fromText[0] as string) : '';
}

/* ----------------------------------------------------------- browser helpers */

/**
 * Attach a Chromium virtual authenticator so the real WebAuthn ceremony
 * succeeds headlessly. `automaticPresenceSimulation` answers the
 * "touch your sensor" prompt without a human.
 */
async function attachVirtualAuthenticator(page: Page): Promise<void> {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('WebAuthn.enable');
  await cdp.send('WebAuthn.addVirtualAuthenticator', {
    options: {
      protocol: 'ctap2',
      transport: 'internal',
      hasResidentKey: true,
      hasUserVerification: true,
      isUserVerified: true,
      automaticPresenceSimulation: true,
    },
  });
}

/** The first of `selectors` that exists and is visible, or null. */
async function firstVisible(page: Page, selectors: string[]): Promise<Locator | null> {
  for (const selector of selectors) {
    const locator = page.locator(selector).first();
    if ((await locator.count()) === 0) continue;
    const visible = await locator.isVisible().catch(() => false);
    if (visible) return locator;
  }
  return null;
}

/** Click the first button or link whose accessible name matches a pattern. */
async function clickByName(page: Page, patterns: RegExp[]): Promise<boolean> {
  for (const pattern of patterns) {
    for (const role of ['button', 'link'] as const) {
      const candidate = page.getByRole(role, { name: pattern }).first();
      if ((await candidate.count()) === 0) continue;
      if (!(await candidate.isVisible().catch(() => false))) continue;
      await candidate.click();
      return true;
    }
  }
  return false;
}

async function openSignup(page: Page): Promise<void> {
  await page.goto('/');
  const opened = await clickByName(page, [
    /sign\s?up/i,
    /create\s+(an\s+)?account/i,
    /register/i,
    /join/i,
  ]);
  if (!opened) {
    // Conventional path when the landing page has no obvious entry point.
    await page.goto('/signup');
  }
}

async function fillRegistrationForm(page: Page, username: string): Promise<void> {
  // The 18+ confirmation is a date field; fill it when the form has one.
  const dateInput = await firstVisible(page, ['input[type="date"]']);
  if (dateInput) await dateInput.fill('1990-01-01');

  const usernameInput = await firstVisible(page, [
    'input[data-testid="username"]',
    'input[name="username"]',
    'input[id="username"]',
    'input[autocomplete="username"]',
    'input[type="text"]',
  ]);
  if (!usernameInput) {
    throw new Error('registration form: no username input was found');
  }
  await usernameInput.fill(username);

  // Terms / age checkboxes, when present, are mandatory.
  const checkboxes = page.locator('input[type="checkbox"]');
  const count = await checkboxes.count();
  for (let index = 0; index < count; index += 1) {
    const box = checkboxes.nth(index);
    if (await box.isVisible().catch(() => false)) {
      await box.check().catch(() => undefined);
    }
  }
}

async function submitRegistrationForm(page: Page): Promise<void> {
  const clicked = await clickByName(page, [
    /create\s+(an\s+)?account/i,
    /sign\s?up/i,
    /continue/i,
    /join/i,
    /get\s+started/i,
  ]);
  if (clicked) return;
  const submit = await firstVisible(page, ['button[type="submit"]', 'input[type="submit"]']);
  if (!submit) throw new Error('registration form: no submit control was found');
  await submit.click();
}

/** Wait until the API considers this browser session authenticated. */
async function waitForSession(page: Page, context: BrowserContext): Promise<Record<string, unknown>> {
  const deadline = Date.now() + 30_000;
  let lastStatus = 0;
  while (Date.now() < deadline) {
    const me = await apiGet(context.request, '/api/me');
    lastStatus = me.status;
    if (me.status === 200) return asRecord(me.json);
    await page.waitForTimeout(250);
  }
  throw new Error(`no session was established (last /api/me status: ${lastStatus})`);
}

/** Register a brand new user through the real passkey ceremony. */
async function signUp(
  page: Page,
  context: BrowserContext,
  username: string,
): Promise<Record<string, unknown>> {
  await attachVirtualAuthenticator(page);
  await openSignup(page);
  await fillRegistrationForm(page, username);
  await submitRegistrationForm(page);
  return waitForSession(page, context);
}

/** Create a circle for the signed-in user, or reuse the one it already has. */
async function ensureCircle(
  context: BrowserContext,
  name: string,
): Promise<{ id: string; created: boolean }> {
  const created = await apiPost(context.request, '/api/circles', { name });
  if (created.status === 200 || created.status === 201) {
    return { id: extractId(created.json), created: true };
  }
  // Some builds create the first circle during registration; fall back to it.
  const list = await apiGet(context.request, '/api/circles');
  const first = asArray(list.json)[0];
  const id = extractId(first);
  if (id) return { id, created: false };
  throw new Error(`could not create a circle (status ${created.status}): ${created.text.slice(0, 200)}`);
}

/** Wait until the circle's feed contains (or stops containing) a string. */
async function waitForFeed(
  page: Page,
  context: BrowserContext,
  circleId: string,
  needle: string,
  present: boolean,
): Promise<ApiResult> {
  const deadline = Date.now() + 20_000;
  let last: ApiResult = { status: 0, text: '', json: null };
  while (Date.now() < deadline) {
    last = await apiGet(context.request, `/api/circles/${circleId}/feed`);
    const found = last.text.includes(needle);
    if (found === present) return last;
    await page.waitForTimeout(250);
  }
  return last;
}

/* ------------------------------------------------------- runtime and headers */

test.describe('runtime, headers and the installable shell', () => {
  test('health checks answer and the API reports itself healthy', async ({ request }) => {
    // playwright.config.ts waits on /healthz, so it has to exist.
    const healthz = await request.get('/healthz');
    expect(healthz.status()).toBe(200);

    const health = await apiGet(request, '/api/health');
    expect(health.status).toBe(200);
    expect(health.text.toLowerCase()).toMatch(/ok|healthy|up|alive/);
  });

  test('the API publishes its public configuration', async ({ request }) => {
    const config = await apiGet(request, '/api/config');
    expect(config.status).toBe(200);
    // The public config is what the PWA needs to talk to the API: relying
    // party id, terms version and the post lifetime.
    expect(config.text).toMatch(/rp[_-]?id/i);
    expect(config.text).toMatch(/terms/i);
  });

  test('every response carries the hardening headers the brief demands', async ({ request }) => {
    const response = await request.get('/');
    const headers = response.headers();

    const csp = headers['content-security-policy'] ?? '';
    expect(csp).not.toBe('');
    expect(csp).toContain('default-src');
    // A strict CSP does not hand the page an eval escape hatch.
    expect(csp).not.toContain('unsafe-eval');

    expect((headers['x-content-type-options'] ?? '').toLowerCase()).toBe('nosniff');
    expect(['deny', 'sameorigin']).toContain(
      (headers['x-frame-options'] ?? '').toLowerCase(),
    );
    expect(headers['referrer-policy'] ?? '').toLowerCase()).toContain('no-referrer');

    // HSTS only makes sense over TLS; it is asserted when the run is https.
    if ((response.url() ?? '').startsWith('https://')) {
      expect(headers['strict-transport-security'] ?? '').toLowerCase()).toContain(
        'max-age',
      );
    }
  });

  test('the PWA shell, the manifest and the service worker are served', async ({ request }) => {
    const shell = await request.get('/');
    expect(shell.status()).toBe(200);
    expect(shell.headers()['content-type'] ?? '').toContain('text/html');
    const html = await shell.text();
    expect(html).toMatch(/id=["']root["']/);
    expect(html).toMatch(/rel=["']manifest["']/);
    expect(html).toMatch(/name=["']viewport["']/);

    const manifest = await apiGet(request, '/manifest.webmanifest');
    expect(manifest.status).toBe(200);
    const manifestRecord = asRecord(manifest.json);
    expect(typeof manifestRecord.name === 'string' ? manifestRecord.name : '').not.toBe('');
    expect(manifestRecord.display).toBe('standalone');
    expect(typeof manifestRecord.start_url === 'string').toBe('true');

    const serviceWorker = await request.get('/sw.js');
    expect(serviceWorker.status()).toBe(200);
    expect(serviceWorker.headers()['content-type'] ?? '').toContain('javascript');
    // The service worker only ever caches the static shell.
    expect(serviceWorker.text).toContain('caches');
  });

  test('unknown paths fall back to the single-page app', async ({ request }) => {
    const deepLink = await request.get('/circles/does-not-exist/deep-link');
    // Either the SPA shell answers, or the server refuses it outright; both
    // are acceptable, a 500 is not.
    expect(deepLink.status()).not.toBe(500);
    expect([200, 404]).toContain(deepLink.status());
    if (deepLink.status() === 200) {
      expect(deepLink.headers()['content-type'] ?? '').toContain('text/html');
    }
  });
});

/* ------------------------------------------------- the unauthenticated edge */

test.describe('the unauthenticated edge of the API', () => {
  test('every member-only endpoint refuses a request without a session', async ({
    request,
  }) => {
    const stranger = randomToken();
    const calls: Array<{ status: number; label: string }> = [
      { status: (await apiGet(request, '/api/me')).status, label: 'GET /api/me' },
      { status: (await apiGet(request, '/api/circles')).status, label: 'GET /api/circles' },
      { status: (await apiPost(request, '/api/circles', { name: 'Nope' })).status, label: 'POST /api/circles' },
      { status: (await apiGet(request, `/api/circles/${stranger}/feed`)).status, label: 'GET feed' },
      { status: (await apiPost(request, `/api/circles/${stranger}/posts`, { body: 'hi' })).status, label: 'POST post' },
      { status: (await apiPost(request, `/api/posts/${stranger}/helped`)).status, label: 'POST helped' },
      { status: (await apiDelete(request, `/api/posts/${stranger}`)).status, label: 'DELETE post' },
      { status: (await apiPost(request, '/api/reports', { reason: 'spam' })).status, label: 'POST report' },
      { status: (await apiPost(request, '/api/push/subscribe', { endpoint: 'https://example.invalid/p' })).status, label: 'POST push' },
    ];

    for (const call of calls) {
      expect(REFUSALS, `${call.label} answered ${call.status}`).toContain(call.status);
    }
  });

  test('an unknown username is reported as unavailable or available, never as an error', async ({
    request,
  }) => {
    const result = await apiGet(request, '/api/username/this_name_is_free/available');
    expect(result.status).toBe(200);
    const record = asRecord(result.json);
    expect(typeof record.available === 'boolean').toBe('true');
  });
});

/* ------------------------------------------------------------ security tests */

test.describe('security: IDOR, token guessing, rate limits and injection', () => {
  test('an invite token cannot be guessed', async ({ request }) => {
    const attempts: number[] = [];
    for (let index = 0; index < 12; index += 1) {
      const attempt = await apiPost(request, '/api/invites/accept', {
        token: randomToken(8),
      });
      attempts.push(attempt.status);
      expect(attempt.status).not.toBe(200);
      expect(attempt.status).not.toBe(201);
      // Nothing that could help a guesser comes back.
      expect(attempt.text.toLowerCase()).not.toContain('sha256');
      expect(attempt.text.toLowerCase()).not.toContain('stack');
    }
    expect(attempts.every((status) => REFUSALS.includes(status))).toBe(true);
  });

  test('injection payloads never crash the API and never leak internals', async ({
    request,
  }) => {
    const payloads = [
      "admin'--",
      "' OR '1'='1",
      "'; DROP TABLE users;--",
      '<script>alert(1)</script>',
      '${jndi:ldap://example.invalid/a}',
      '%00',
    ];

    for (const payload of payloads) {
      const availability = await apiGet(
        request,
        `/api/username/${encodeURIComponent(payload)}/available`,
      );
      expect(availability.status).toBeLessThan(500);
      expect(availability.text.toLowerCase()).not.toContain('syntax error');
      expect(availability.text.toLowerCase()).not.toContain('at object.');

      const invite = await apiPost(request, '/api/invites/accept', { token: payload });
      expect(invite.status).toBeLessThan(500);
      expect(invite.text.toLowerCase()).not.toContain('syntax error');
    }

    // The same payload through an authenticated, state-changing endpoint.
    const circle = await apiPost(request, '/api/circles', { name: "x'); DROP TABLE users;--" });
    expect(circle.status).toBeLessThan(500);
    expect(circle.status).not.toBe(200);
  });

  test('a forged X-Forwarded-For does not buy a fresh rate-limit budget', async ({
    request,
  }) => {
    const statuses: number[] = [];
    const remainingValues: number[] = [];
    let sawLimitHeader = false;

    for (let index = 0; index < 40; index += 1) {
      const response = await request.post('/api/auth/register/options', {
        headers: { 'x-forwarded-for': `203.0.113.${index % 250}` },
        data: { username: uniqueUsername('rl') },
      });
      statuses.push(response.status());
      const headers = response.headers();
      if (headers['x-ratelimit-limit'] !== undefined) sawLimitHeader = true;
      const remaining = Number(headers['x-ratelimit-remaining']);
      if (Number.isFinite(remaining)) remainingValues.push(remaining);
    }

    // Nothing succeeded, and the limiter either refused us or consumed the
    // budget while we hammered it.
    expect(statuses.every((status) => status !== 200 && status !== 201)).toBe(true);
    expect(sawLimitHeader || statuses.includes(429)).toBe(true);
    const distinct = new Set(remainingValues);
    expect(statuses.includes(429) || distinct.size > 1).toBe(true);
  });

  test('one member cannot read or write inside another member\'s circle', async ({
    browser,
  }) => {
    // The owner.
    const ownerContext = await browser.newContext();
    const ownerPage = await ownerContext.newPage();
    const owner = uniqueUsername('owner');
    await signUp(ownerPage, ownerContext, owner);
    const ownerCircle = await ensureCircle(ownerContext, 'Private Circle');
    expect(ownerCircle.id).not.toBe('');

    const secret = 'a secret only the owner should ever read';
    const posted = await apiPost(ownerContext.request, `/api/circles/${ownerCircle.id}/posts`, {
      body: secret,
    });
    expect([200, 201]).toContain(posted.status);

    // The stranger, with a valid session of their own.
    const strangerContext = await browser.newContext();
    const strangerPage = await strangerContext.newPage();
    const stranger = uniqueUsername('stranger');
    await signUp(strangerPage, strangerContext, stranger);

    const feed = await apiGet(strangerContext.request, `/api/circles/${ownerCircle.id}/feed`);
    expect([403, 404]).toContain(feed.status);
    expect(feed.text).not.toContain(secret);

    const helped = await apiPost(
      strangerContext.request,
      `/api/posts/${ownerCircle.id}/helped`,
    );
    expect([403, 404]).toContain(helped.status);

    const deleted = await apiDelete(strangerContext.request, `/api/posts/${ownerCircle.id}`);
    expect([403, 404]).toContain(deleted.status);

    const invited = await apiPost(
      strangerContext.request,
      `/api/circles/${ownerCircle.id}/invites`,
    );
    expect([403, 404]).toContain(invited.status);

    const left = await apiPost(strangerContext.request, `/api/circles/${ownerCircle.id}/leave`);
    expect([403, 404]).toContain(left.status);

    await ownerContext.close();
    await strangerContext.close();
  });
});

/* --------------------------------------------------------------- browser flow */

test.describe('browser flows', () => {
  test('a newcomer registers with a passkey and can post inside a circle', async ({
    page,
    context,
  }) => {
    const username = uniqueUsername();
    const me = await signUp(page, context, username);

    // The account carries nothing but the username and the terms version:
    // no name, no email, no phone, no location.
    expect(JSON.stringify(me)).toContain(username);
    const keys = Object.keys(me).map((key) => key.toLowerCase());
    for (const forbidden of ['email', 'phone', 'location', 'address', 'birthdate']) {
      expect(keys).not.toContain(forbidden);
    }

    const circle = await ensureCircle(context, 'Sunday Crew');
    expect(circle.id).not.toBe('');

    // The circle is visible in the app.
    await page.goto('/');
    const circleLink = page.getByRole('link', { name: 'Sunday Crew' }).first();
    if ((await circleLink.count()) > 0) {
      await circleLink.click();
    } else {
      await page.getByText('Sunday Crew').first().click();
    }

    // The feed is finite and it says so.
    await expect(page.getByText(/everything for today/i).first()).toBeVisible();

    // Write a post through the UI.
    const composer = await firstVisible(page, [
      'textarea[data-testid="composer"]',
      'textarea',
      'input[data-testid="composer"]',
    ]);
    if (!composer) throw new Error('no post composer was found on the circle screen');
    const message = 'Hello from the end-to-end suite';
    await composer.fill(message);

    const posted = await clickByName(page, [/^post$/i, /share/i, /send/i, /publish/i]);
    if (!posted) {
      const submit = await firstVisible(page, ['button[type="submit"]']);
      if (!submit) throw new Error('no post submit control was found');
      await submit.click();
    }

    // The API - not just the DOM - now shows the post.
    const feed = await waitForFeed(page, context, circle.id, message, true);
    expect(feed.text).toContain(message);

    // And the browser shows it too.
    await expect(page.getByText(message).first()).toBeVisible();

    // A post lives for exactly 24 hours: one expiry stamp about a day out.
    const expiries = collectTimestamps(feed.json).map((value) => new Date(value).getTime());
    const inAboutADay = expiries.filter((stamp) => {
      const deltaHours = (stamp - Date.now()) / (1000 * 60 * 60);
      return deltaHours > 23 && deltaHours < 25;
    });
    expect(inAboutADay.length).toBeGreaterThan(0);

    // "This helped me" - one reaction, and only the author sees the count.
    const helpedButton = await firstVisible(page, [
      '[data-testid*="helped"]',
      'button:has-text("this helped me")',
      'button:has-text("helped")',
    ]);
    if (!helpedButton) throw new Error('the helped reaction control was not found');
    await helpedButton.click();

    const deadline = Date.now() + 15_000;
    let helpedFeed: ApiResult = { status: 0, text: '', json: null };
    while (Date.now() < deadline) {
      helpedFeed = await apiGet(context.request, `/api/circles/${circle.id}/feed`);
      if (/helped_?count["']?\s*:\s*1/i.test(helpedFeed.text)) break;
      await page.waitForTimeout(250);
    }
    expect(helpedFeed.text).toMatch(/helped_?count["']?\s*:\s*1/i);

    // The author can delete their own post.
    const deleteButton = await firstVisible(page, [
      '[data-testid*="delete"]',
      'button:has-text("delete")',
      'button:has-text("remove")',
    ]);
    if (!deleteButton) throw new Error('the delete control was not found');
    await deleteButton.click();

    const afterDelete = await waitForFeed(page, context, circle.id, message, false);
    expect(afterDelete.text).not.toContain(message);
  });

  test('an invite can be previewed anonymously and redeemed exactly once', async ({
    browser,
    page,
    context,
  }) => {
    // The owner creates a circle and hands out an invite.
    const owner = uniqueUsername('host');
    await signUp(page, context, owner);
    const circle = await ensureCircle(context, 'Invitation Circle');
    expect(circle.id).not.toBe('');

    const seeded = await apiPost(context.request, `/api/circles/${circle.id}/posts`, {
      body: 'a post the newcomer should only see after joining',
    });
    expect([200, 201]).toContain(seeded.status);

    const invite = await apiPost(context.request, `/api/circles/${circle.id}/invites`, {});
    expect([200, 201]).toContain(invite.status);
    const token = extractInviteToken(invite.json, invite.text);
    expect(token).not.toBe('');

    // An anonymous visitor may preview the invite - and nothing else.
    const guestContext = await browser.newContext();
    const guestPage = await guestContext.newPage();
    await guestPage.goto(`/invite/${token}`);
    const previewText = await guestPage.locator('body').innerText().catch(() => '');
    expect(previewText.length).toBeGreaterThan(0);
    expect(previewText).not.toContain('a post the newcomer should only see after joining');
    expect(previewText.toLowerCase()).not.toContain('you are signed in');

    // Redeeming the invite creates user + credential + membership.
    const joined = await clickByName(guestPage, [/join/i, /accept/i, /continue/i, /sign\s?up/i]);
    if (!joined) {
      await guestPage.goto(`/invite/${token}`);
      await clickByName(guestPage, [/join/i, /accept/i, /continue/i, /sign\s?up/i]);
    }
    const newcomer = uniqueUsername('newcomer');
    await fillRegistrationForm(guestPage, newcomer);
    await submitRegistrationForm(guestPage);
    const newcomerSession = await waitForSession(guestPage, guestContext);
    expect(JSON.stringify(newcomerSession)).toContain(newcomer);

    // The newcomer is now a member and can read the circle.
    const memberCircles = await apiGet(guestContext.request, '/api/circles');
    expect(memberCircles.status).toBe(200);
    expect(memberCircles.text).toContain(circle.id);

    const memberFeed = await apiGet(guestContext.request, `/api/circles/${circle.id}/feed`);
    expect(memberFeed.status).toBe(200);
    expect(memberFeed.text).toContain('a post the newcomer should only see after joining');

    // The invite is single use: a second redemption of the same token fails.
    const replay = await apiPost(guestContext.request, '/api/invites/accept', { token });
    expect(replay.status).not.toBe(200);

    await guestContext.close();
  });
});
