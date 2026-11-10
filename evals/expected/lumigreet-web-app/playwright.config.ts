/**
 * LumiGreet - Playwright configuration for the end-to-end suite.
 *
 * WHAT THIS CONFIG IS RESPONSIBLE FOR
 * ------------------------------------
 * It wires the Playwright runner to the three things the suite needs:
 *
 *   1. the API under test (the `api` service, `node backend/dist/server.js`),
 *   2. the device matrix the brief asks for (M5): desktop Chrome, Safari and
 *      Firefox plus mobile Safari (iOS) and mobile Chrome (Android),
 *   3. a deterministic base URL that the browser, the WebAuthn relying party
 *      id and the CORS allow-list all agree on.
 *
 * WHAT IT DELIBERATELY DOES NOT DO
 * --------------------------------
 * It never starts the worker or the scheduler. Those are separate processes
 * (`npm run start:worker`, `npm run start:scheduler`) and separate compose
 * services (`worker`, `scheduler`); the daily-push cadence is owned by the
 * scheduler alone. Starting a second scheduler here would double-fire the
 * daily push and make the suite non-deterministic. The suite talks to the API
 * only.
 *
 * HOW TO RUN IT
 * -------------
 *   # Local: builds the app, applies the migrations, boots the API, runs the
 *   # suite against http://127.0.0.1:8080 (needs a PostgreSQL 16 instance).
 *   npm run test:e2e
 *
 *   # Against the docker stack (worker + scheduler + api already running):
 *   docker compose up -d --build
 *   E2E_NO_WEBSERVER=1 npm run test:e2e
 *
 *   # Against a deployed environment:
 *   E2E_NO_WEBSERVER=1 E2E_BASE_URL=https://staging.example.com npm run test:e2e
 *
 * ENVIRONMENT VARIABLES
 * ---------------------
 *   E2E_BASE_URL        base URL of the app under test (default below)
 *   E2E_PORT / PORT     port of the API (default 8080)
 *   E2E_NO_WEBSERVER    1 = do not boot an API, use E2E_BASE_URL as-is
 *   E2E_SKIP_BUILD      1 = do not rebuild before the run (dist already built)
 *   E2E_RELAX_RATE_LIMITS 1 = raise the signup/circle/global rate limits for
 *                       long suites; off by default so the rate-limit tests
 *                       keep asserting against the production defaults
 *   DATABASE_URL        PostgreSQL connection string for the test database
 *   VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY
 *                       needed only by the push-delivery tests; without them
 *                       the API runs with push disabled (`/readyz` reports
 *                       `push: off`) and the push specs skip themselves
 */

import { defineConfig, devices } from '@playwright/test';

/* ------------------------------------------------------------- helpers */

const truthy = (value: string | undefined): boolean =>
  ['1', 'true', 'yes', 'on'].includes((value ?? '').trim().toLowerCase());

const IS_CI = truthy(process.env.CI);

const PORT = Number(process.env.E2E_PORT ?? process.env.PORT ?? 8080);
const HOST = process.env.E2E_HOST ?? '127.0.0.1';

/** The app under test. `E2E_BASE_URL` wins; otherwise the local API. */
const BASE_URL = (process.env.E2E_BASE_URL ?? `http://${HOST}:${PORT}`).replace(/\/+$/, '');

/**
 * Hostname of the app under test. It is also the WebAuthn relying-party id,
 * so it has to match the host the browser actually talks to.
 */
const RP_ID = process.env.RP_ID ?? (() => {
  try {
    return new URL(BASE_URL).hostname;
  } catch {
    return 'localhost';
  }
})();

/** 1 = the stack is already up (docker compose, staging); boot nothing. */
const USE_EXTERNAL_SERVER = truthy(process.env.E2E_NO_WEBSERVER);

/** 1 = `frontend/dist` and `backend/dist` already exist; do not rebuild. */
const SKIP_BUILD = truthy(process.env.E2E_SKIP_BUILD);

/**
 * The e2e database. An operator-supplied DATABASE_URL (or TEST_DATABASE_URL)
 * always wins, so the suite can run against a dedicated CI database.
 */
const DATABASE_URL =
  process.env.DATABASE_URL ??
  process.env.TEST_DATABASE_URL ??
  'postgres://lumigreet:lumigreet@127.0.0.1:5432/lumigreet_e2e';

/** At least 32 characters, as `config.ts` requires in every environment. */
const SESSION_SECRET =
  process.env.SESSION_SECRET ??
  'e2e-only-session-secret-e2e-only-session-secret';

/**
 * The API rate-limits signups (5/hour/IP) and circle creation (3/hour/IP) by
 * default. A long suite trips that on its own, so the limits can be lifted
 * with E2E_RELAX_RATE_LIMITS=1. The default is OFF because the suite has
 * tests that assert the rate-limit response itself.
 */
const RELAXED_RATE_LIMITS = truthy(process.env.E2E_RELAX_RATE_LIMITS);

/**
 * Chromium refuses to start its sandbox as root inside a container, which is
 * how the suite often runs. Opt in with PLAYWRIGHT_CHROMIUM_NO_SANDBOX=1.
 */
const CHROMIUM_NO_SANDBOX = truthy(process.env.PLAYWRIGHT_CHROMIUM_NO_SANDBOX);
const chromiumLaunchOptions = CHROMIUM_NO_SANDBOX
  ? { launchOptions: { args: ['--no-sandbox', '--disable-dev-shm-usage'] } }
  : {};

/**
 * The API is booted from the repository root (the directory of this file),
 * which is where `package.json` and the `frontend/` + `backend/` trees live.
 */
const SERVER_COMMAND = [
  SKIP_BUILD ? '' : 'npm run build',
  'npm run migrate',
  'node backend/dist/server.js',
]
  .filter(Boolean)
  .join(' && ');

/* --------------------------------------------------------------- config */

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: /.*\.spec\.ts/,
  testIgnore: /node_modules|\.versions|\.revisions/,

  /**
   * One worker, always. Every spec talks to the same API and the same
   * database, and the API rate-limits per IP; parallel workers would fight
   * over the same rows and the same buckets.
   */
  fullyParallel: false,
  workers: 1,
  forbidOnly: IS_CI,
  retries: IS_CI ? 1 : 0,
  timeout: 60_000,
  globalTimeout: 30 * 60_000,

  expect: {
    timeout: 10_000,
    toHaveScreenshot: {
      // Cross-browser font and antialiasing differences.
      maxDiffPixelRatio: 0.02,
      animations: 'disabled',
    },
  },

  reporter: IS_CI
    ? [
        ['github'],
        ['list'],
        ['html', { open: 'never', outputFolder: 'playwright-report' }],
      ]
    : [
        ['list'],
        ['html', { open: 'never', outputFolder: 'playwright-report' }],
      ],

  outputDir: 'test-results',
  snapshotPathTemplate: '{testDir}/__screenshots__/{projectName}/{arg}{ext}',

  metadata: {
    app: 'LumiGreet',
    suite: 'e2e',
    brief: 'M5 - installable, offline-capable PWA across the device matrix',
  },

  use: {
    baseURL: BASE_URL,
    actionTimeout: 15_000,
    navigationTimeout: 30_000,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
    ignoreHTTPSErrors: true,
  },

  projects: [
    {
      name: 'desktop-chrome',
      use: { ...devices['Desktop Chrome'], ...chromiumLaunchOptions },
    },
    {
      name: 'desktop-safari',
      use: { ...devices['Desktop Safari'] },
    },
    {
      name: 'desktop-firefox',
      use: { ...devices['Desktop Firefox'] },
    },
    {
      name: 'mobile-safari-ios',
      use: { ...devices['iPhone 12'] },
    },
    {
      name: 'mobile-chrome-android',
      use: { ...devices['Pixel 5'], ...chromiumLaunchOptions },
    },
  ],

  /**
   * The API under test.
   *
   * The command is deliberately the same one the compose stack runs:
   * build -> migrate -> `node backend/dist/server.js`. `npm run migrate`
   * applies every `backend/migrations/*.sql` file through the same runner the
   * api, the worker and the scheduler use, so the schema is identical
   * everywhere.
   *
   * The readiness probe is `/readyz`, not `/healthz`: `/readyz` answers 503
   * until PostgreSQL actually answers, so the suite never starts against a
   * half-migrated database.
   */
  ...(USE_EXTERNAL_SERVER
    ? {}
    : {
        webServer: {
          command: SERVER_COMMAND,
          url: `${BASE_URL}/readyz`,
          reuseExistingServer: !IS_CI,
          timeout: 240_000,
          stdout: 'pipe',
          stderr: 'pipe',
          env: {
            NODE_ENV: 'test',
            LOG_LEVEL: process.env.LOG_LEVEL ?? 'info',
            HOST,
            PORT: String(PORT),

            /* the browser origin, the public URL and the WebAuthn RP id all
               have to agree, or the origin check or the passkey ceremony
               fails before the first assertion runs */
            ALLOWED_ORIGINS: BASE_URL,
            PUBLIC_URL: BASE_URL,
            RP_ID,
            RP_NAME: process.env.RP_NAME ?? 'LumiGreet',

            /* plain http on the loopback interface: no secure cookie, no
               proxy in front of the app */
            SESSION_COOKIE_SECURE: 'false',
            TRUST_PROXY: 'false',
            ALLOW_TEST_CLOCK: 'true',

            SESSION_SECRET,
            DATABASE_URL,
            TEST_DATABASE_URL: process.env.TEST_DATABASE_URL ?? DATABASE_URL,
            DATABASE_SSL: 'false',

            /* the built PWA is served by the API process, exactly as the
               `web` container does it */
            STATIC_DIR: 'frontend/dist',
            MIGRATIONS_DIR: 'backend/migrations',

            E2E_BASE_URL: BASE_URL,

            ...(RELAXED_RATE_LIMITS
              ? {
                  SIGNUP_RATE_LIMIT: '1000',
                  SIGNUP_RATE_WINDOW_MINUTES: '1',
                  CIRCLE_CREATION_RATE_LIMIT: '1000',
                  CIRCLE_CREATION_RATE_WINDOW_MINUTES: '1',
                  GLOBAL_RATE_LIMIT: '10000',
                }
              : {}),
          },
        },
      }),
});
