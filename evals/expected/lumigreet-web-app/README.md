# LumiGreet

**A small warm circle where people post one thing a day and nobody is ever more than a day behind.**

LumiGreet is a private, invite-only social web app for small trusted circles (the
*Clique* MVP). A circle holds at most five people. Each member writes one short
post per day. Posts live for exactly 24 hours and then disappear. One prompt per
circle per day arrives by Web Push, at a disclosed coarse local time. There are
no ads, no trackers, no analytics, no follower counts and no infinite scroll.

This repository contains the whole product: a TypeScript backend (Fastify +
PostgreSQL), a React/Vite progressive web app, a background worker and
scheduler, the local/staging stack, the test suites and the CI/CD pipelines.

---

## Table of contents

1. [What it does](#1-what-it-does)
2. [Stack at a glance](#2-stack-at-a-glance)
3. [Quick start](#3-quick-start)
4. [The services](#4-the-services)
5. [Repository layout](#5-repository-layout)
6. [Configuration](#6-configuration)
7. [The API](#7-the-api)
8. [Rules of the product](#8-rules-of-the-product)
9. [Circle lifecycle](#9-circle-lifecycle)
10. [Security model](#10-security-model)
11. [Privacy stance](#11-privacy-stance)
12. [Accessibility and browsers](#12-accessibility-and-browsers)
13. [Tests](#13-tests)
14. [CI/CD](#14-cicd)
15. [Deployment](#15-deployment)
16. [Operations](#16-operations)
17. [Legal review checklist](#17-legal-review-checklist)
18. [Open decisions](#18-open-decisions)
19. [Non-goals for the Clique MVP](#19-non-goals-for-the-clique-mvp)

---

## 1. What it does

| Capability | Behaviour |
| --- | --- |
| **Sign-up** | Passkeys (WebAuthn) only. No password, no e-mail address, no phone number, no name required. |
| **Circles** | You create a circle or join one with an invite token. Maximum five active members. |
| **Invites** | A 128-bit URL-safe token, single use, expires after 7 days. Only the hash is stored; the raw token is never logged. |
| **Posts** | One post per member per day, up to 1 000 characters, visible for exactly 24 hours. |
| **Feed** | Newest first, finite (max 50 items) and it ends with *"that's everything for today"*. |
| **Daily prompt** | One prompt per circle per day, chosen deterministically from a bank of 30 hand-written prompts. |
| **Notifications** | Exactly one Web Push per circle per day, at the disclosed coarse local time (default 18:00, ±45 min of jitter). |
| **Leaving** | Leave and rejoin within 24 hours — the seat is held for you. |
| **Removal** | Final. No rejoin. |
| **Succession** | If the owner leaves, the longest-standing member is offered the circle (48 hours to answer). |
| **Quiet circles** | A warning after 5 quiet days, dissolution after 7. |
| **Reports** | A member can report a post; a snapshot is kept for 30 days and reviewed by an operator. |
| **Deletion** | Delete your account, your posts and your circle memberships. |

### The promise in one paragraph

A circle is small enough that everybody knows everybody. Nothing you write is
permanent, nothing is broadcast, and nothing about you is needed to use the
app. When you post, the people you chose see one line from you for a day, and
then the day is over.

---

## 2. Stack at a glance

| Layer | Choice | Why |
| --- | --- | --- |
| Language | TypeScript (Node ≥ 22) | One language for the API, the worker and the UI. |
| HTTP server | Fastify 5 | Small, fast, schema-friendly. |
| Database | PostgreSQL 16 | Relational data with real transactions for membership and succession. |
| DB access | `pg` + hand-written SQL | No ORM: the queries are the contract, and they are readable. |
| Validation | Zod | One shape per payload, reused by the API and the UI. |
| Auth | WebAuthn / passkeys (`@simplewebauthn`) | No password to phish, leak or forget. |
| Push | Web Push with VAPID (`web-push`) | No APNs/FCM vendor account needed. |
| Frontend | React 19 + Vite 6, installable PWA | One build, works as a tab and as an installed app. |
| Edge | Caddy 2.8 | TLS (ACME) and a single same-origin entry point. |
| Tests | Vitest (unit + integration), Playwright (e2e) | Fast unit tests, real-database integration tests, browser-level flows. |
| Packaging | Docker + Compose | One command for a full local stack. |

---

## 3. Quick start

### The whole stack in Docker (recommended)

```bash
cp .env.example .env          # fill in at least SESSION_SECRET
docker compose up -d          # db + migrate + api + worker + scheduler + web + proxy
docker compose logs -f api
```

Then open **<http://localhost:8080>**.

Migrations run automatically: the one-shot `migrate` service applies
`backend/migrations/*.sql` and exits; `api`, `worker` and `scheduler` only
start once it has succeeded.

Tear it down (including the database volume) with:

```bash
docker compose down -v
```

### Local development without Docker

You need a PostgreSQL 16 you can reach (a local one, or `docker compose up -d db`).

```bash
npm install
cp .env.example .env
npm run migrate        # applies backend/migrations to DATABASE_URL
npm run dev            # API on :8080, Vite dev server on :5173
```

`ALLOWED_ORIGINS` in `.env.example` already contains both
`http://localhost:8080` and `http://localhost:5173`, so the dev server can talk
to the API cross-origin while the cookie stays first-party in production.

### Web Push keys

Push is optional. Without VAPID keys the app runs fine and the daily prompt is
delivered in-app only (`isPushConfigured()` is the single source of truth for
that decision). To enable push:

```bash
npx web-push generate-vapid-keys
# put the outputs into .env:
#   VAPID_PUBLIC_KEY=...
#   VAPID_PRIVATE_KEY=...
#   VAPID_SUBJECT=mailto:you@example.com
```

### Everyday commands

| Command | What it does |
| --- | --- |
| `npm run build` | Builds the frontend (Vite) and the backend (tsc → `backend/dist`). |
| `npm run dev` | API + Vite dev server with watch mode. |
| `npm run migrate` | Applies pending migrations. |
| `npm run typecheck` | Type-checks the whole repo (`lint` is an alias for it). |
| `npm test` | Unit tests, then integration tests. |
| `npm run test:unit` | Vitest, `tests/unit`. |
| `npm run test:integration` | Vitest against a real PostgreSQL, `tests/integration`. |
| `npm run test:e2e` | Playwright, `tests/e2e`. |
| `npm run start` / `start:worker` / `start:scheduler` | Run one process locally. |

---

## 4. The services

`compose.yaml` starts seven containers: six long-running services and one
one-shot migration job.

| Service | Image / command | Role | Published port |
| --- | --- | --- | --- |
| `db` | `postgres:16-alpine` | The database, with `pg_isready` health check. | `${POSTGRES_PORT:-5432}` |
| `migrate` | `node backend/dist/db.js migrate` | Applies migrations, then exits 0. | — |
| `api` | `node backend/dist/server.js` | Fastify: JSON API, static PWA shell, `/healthz`, `/readyz`. | internal `:8080` |
| `worker` | `node backend/dist/worker.js` | The timer loop: purges, warnings, dissolution. | — |
| `scheduler` | `node backend/dist/scheduler.js` | The daily job: one prompt + one push per circle. | — |
| `web` | nginx-style static image | The built PWA (`frontend/dist`). | — |
| `proxy` | `caddy:2.8-alpine` | The only host-facing service: TLS, `/api/*` → api, everything else → web. | `${HTTP_PORT:-8080}` |

Notes:

* **One origin.** The proxy is the only service that publishes a port, so the
  PWA and the API are always same-origin and the session cookie is always
  first-party. Set `DOMAIN=example.com` and Caddy obtains a certificate over
  ACME automatically.
* **No port juggling for developers.** You never need to know the API's port
  once the proxy is up.
* **No overlapping ticks.** The worker reschedules itself with a timeout rather
  than an interval, so a slow tick can never overlap the next one.

---

## 5. Repository layout

```
.
├── backend/
│   ├── src/
│   │   ├── server.ts      # Fastify app: helmet, cookies, rate limit, routes, static, SPA fallback
│   │   ├── routes.ts      # the API surface — the single method+path table
│   │   ├── domain.ts      # pure rules + injectable clock (no DB, no network, no Date.now())
│   │   ├── scheduler.ts   # the timer rules, one per duty, all clock-injectable
│   │   ├── worker.ts      # the loop that drives the scheduler + the daily push
│   │   ├── push.ts        # Web Push transport (VAPID, dead-subscription handling)
│   │   ├── db.ts          # pg pool, transactions, migration runner
│   │   └── config.ts      # environment → typed AppConfig, with production guards
│   ├── migrations/        # ordered SQL migrations, applied by `npm run migrate`
│   └── dist/              # build output (git-ignored)
├── frontend/
│   ├── index.html         # PWA shell: manifest, theme colour, noindex, no-referrer
│   ├── public/            # icons, manifest, service worker
│   └── src/               # React 19 app
├── infra/Caddyfile        # reverse proxy + TLS
├── prompts/first-30.md    # the hand-written prompt bank (mirrored in scheduler.ts)
├── tests/
│   ├── unit/              # pure rule tests, fake clock
│   ├── integration/       # real PostgreSQL, time travel
│   ├── e2e/               # Playwright browser flows
│   └── security/          # the security regression suite
├── docs/                  # product notes, legal drafts, runbooks
├── .github/workflows/     # CI (build → unit → integration → e2e) and deploy
├── compose.yaml
├── Dockerfile
├── package.json
└── .env.example
```

---

## 6. Configuration

Everything is configured through the environment; nothing sensitive is committed.
Copy `.env.example` to `.env` and edit it.

### Core

| Variable | Default | Notes |
| --- | --- | --- |
| `NODE_ENV` | `production` | `production` enables the strict config guards. |
| `LOG_LEVEL` | `info` | `debug` \| `info` \| `warn` \| `error`. |
| `HOST` / `PORT` | `0.0.0.0` / `8080` | Where the API listens inside the container. |
| `PUBLIC_URL` | `http://localhost:8080` | The canonical URL, used in links. |
| `TRUST_PROXY` | `true` | The proxy sits in front of the API. |
| `ALLOWED_ORIGINS` | `http://localhost:8080,http://localhost:5173` | Origin allow-list for CORS and WebAuthn. |
| `LOG_FORMAT` | `json` | Structured logs; secrets and content are redacted. |

### WebAuthn / passkeys

| Variable | Default | Notes |
| --- | --- | --- |
| `RP_ID` | `localhost` | Must match the domain. |
| `RP_NAME` | `LumiGreet` | Shown by the authenticator. |
| `WEBAUTHN_ORIGIN` | — | Explicit origin when `PUBLIC_URL` is not enough. |
| `WEBAUTHN_RESIDENT_KEY` | `true` | Discoverable ("resident") credentials: no email, no username at the ceremony. |
| `WEBAUTHN_USER_VERIFICATION` | `preferred` | `required` is available if you want the strongest posture. |

### Session and CSRF

| Variable | Default | Notes |
| --- | --- | --- |
| `SESSION_SECRET` | dev placeholder | **Required in production.** Signs the session cookie. |
| `SESSION_TTL_HOURS` | `168` | Session lifetime (7 days). |
| `SESSION_COOKIE_SECURE` | `false` locally | **Must be `true` in production** (HTTPS only). |
| `SESSION_COOKIE_SAMESITE` | `lax` | `lax` \| `strict`. |
| `CSRF_HEADER_NAME` | `x-csrf-token` | The header the API requires on state-changing calls. |

### Database

| Variable | Default | Notes |
| --- | --- | --- |
| `DATABASE_URL` | `postgres://lumigreet:…@db:5432/lumigreet` | Connection string. |
| `DATABASE_POOL_MAX` | `10` | Pool size. |
| `DATABASE_SSL` | `false` | `true` for managed databases. |
| `MIGRATIONS_DIR` | `backend/migrations` | Where the migration runner looks. |

### Push

| Variable | Default | Notes |
| --- | --- | --- |
| `VAPID_PUBLIC_KEY` | *(empty)* | Empty ⇒ push disabled, in-app delivery only. |
| `VAPID_PRIVATE_KEY` | *(empty)* | Never logged, never returned by the API. |
| `VAPID_SUBJECT` | `mailto:hello@example.invalid` | Contact address for the push service. |
| `DAILY_PUSH_LOCAL_HOUR` | `18` | The disclosed coarse local hour. |
| `DAILY_PUSH_JITTER_MINUTES` | `45` | Random offset inside the disclosed window. |

### Product policy (all overridable)

| Variable | Default | Meaning |
| --- | --- | --- |
| `MAX_CIRCLE_MEMBERS` | `5` | Active members per circle. |
| `MAX_POST_CHARS` | `1000` | Length limit of a post. |
| `POST_TTL_HOURS` | `24` | How long a post lives. |
| `SEAT_HOLD_HOURS` | `24` | How long a seat is held after leaving. |
| `INVITE_TTL_HOURS` | `168` | Invite lifetime (7 days). |
| `CIRCLE_WARNING_HOUR` | `120` | Quiet-circle warning (5 days). |
| `CIRCLE_INACTIVITY_HOURS` | `168` | Quiet-circle dissolution (7 days). |
| `SUCCESSION_TIMEOUT_HOURS` | `48` | Time to answer a succession offer. |
| `OWNER_RECLAIM_HOURS` | `24` | Time to reclaim a circle after leaving it. |
| `REPORT_RETENTION_DAYS` | `30` | Retention of report snapshots. |
| `OPERATOR_TOKEN_HASHES` | *(empty)* | Hashes of the operator/support tokens. Empty ⇒ the operator endpoints are disabled. |

### Test-only

| Variable | Default | Notes |
| --- | --- | --- |
| `ALLOW_TEST_CLOCK` | `false` | Lets the integration tests move the clock. **Never enable it in production** — the config refuses to start if it is set there. |

### Local / infrastructure only

| Variable | Default | Notes |
| --- | --- | --- |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `lumigreet` / `change-me-local-only` / `lumigreet` | Local database credentials. |
| `POSTGRES_PORT` | `5432` | Host port of the database. |
| `HTTP_PORT` | `8080` | Host port of the proxy. |
| `DOMAIN` | `:80` | `:80` for local HTTP; a real domain enables Caddy ACME TLS. |
| `ACME_EMAIL` | `ops@example.invalid` | Contact address for the ACME account. |

---

## 7. The API

* All endpoints speak **JSON** and are mounted under **`/api/`**.
* The method + path table lives in exactly one place: **`backend/src/routes.ts`**.
  Read that file for the authoritative list; this section describes what the
  groups cover.
* `GET /healthz` — liveness. `GET /readyz` — readiness (database reachable).
* Unknown `/api/*` paths return a JSON `404`; everything else falls through to
  the SPA shell, so client-side routes deep-link correctly.

| Group | What it covers |
| --- | --- |
| **Auth / passkeys** | Registration and assertion ceremonies, session creation, session probe, sign-out. |
| **Circles** | Create, list, join, view, leave, close, set the circle name/prompt, transfer ownership. |
| **Invites** | Mint an invite token (returned once), consume it, list the invites of a circle. |
| **Posts** | Write today's post, edit/delete your own post, read a post, mark "helped". |
| **Feed** | The visible feed for a circle: newest first, expired and deleted removed, capped at 50. |
| **Prompts** | Today's prompt for the circle. |
| **Membership** | Members of a circle, roles, statuses, seat holds, succession offers, reclaim. |
| **Reports** | File a report, list your own reports. |
| **Support** | The operator surface: report queue, moderation actions, removal. Disabled unless `OPERATOR_TOKEN_HASHES` is set. |
| **Push** | Register a Web Push subscription, delete it, fetch the VAPID public key. |
| **Account** | Export your data, delete your account. |

Conventions:

* **Authentication** is the session cookie (`lg_session`), `HttpOnly`, `Secure`
  in production, `SameSite=Lax`.
* **CSRF**: state-changing requests must carry the `x-csrf-token` header that
  matches the session's token, and the `Origin` must be on the allow-list.
* **Errors** are `{"error": {"code": "...", "message": "..."}}` with a stable
  machine-readable `code`.
* **Validation** errors carry the offending `field`.

---

## 8. Rules of the product

The rules live in `backend/src/domain.ts` and `backend/src/scheduler.ts` as
pure functions of their arguments plus an **injectable clock**. No rule reads
`Date.now()` by itself — which is exactly what makes "what happens at 04:00 on
the eighth day" a question with an answer, and what makes the tests
deterministic.

### Timings

| Rule | Value | Where |
| --- | --- | --- |
| A post lives for | exactly 24 h | `POST_TTL_HOURS` |
| A seat is held after leaving | 24 h | `SEAT_HOLD_HOURS` |
| An unused invite expires | 7 days | `INVITE_TTL_HOURS` |
| A succession offer times out | 48 h | `SUCCESSION_TIMEOUT_HOURS` |
| An owner may reclaim | 24 h | `OWNER_RECLAIM_HOURS` |
| Quiet-circle warning | 5 days | `CIRCLE_WARNING_HOUR` |
| Quiet-circle dissolution | 7 days | `CIRCLE_INACTIVITY_HOURS` |
| Report snapshot retention | 30 days | `REPORT_RETENTION_DAYS` |
| Closure tombstone retention | 30 days | `TOMBSTONE_RETENTION_DAYS` |
| The daily push lands | 18:00 local ± 45 min | `DAILY_PUSH_LOCAL_HOUR`, `DAILY_PUSH_JITTER_MINUTES` |
| The scheduler ticks | every 5 minutes | `TICK_INTERVAL_MS` |

### Usernames

* 3–20 characters, letters/digits/underscore only.
* Case-insensitively unique (enforced by a unique index on `lower(username)`).
* Reserved names are rejected (`admin`, `support`, `root`, `official`, …).
* A short blocklist of names that read as an attack or as spam is rejected
  *before* the database is asked.

### Posts and the feed

* One post per member per day; a post can be edited or deleted by its author.
* Deleted and expired posts never appear in the feed.
* The feed is finite on purpose — there is no infinite scroll in the Clique MVP —
  and it ends with the line *"that's everything for today"*.

### The daily prompt and the daily push

* Exactly **one** prompt per circle per day, chosen deterministically from the
  bank of 30 hand-written prompts (`prompts/first-30.md`, mirrored in
  `scheduler.ts`) so a circle sees the same prompt all day and different
  circles see different prompts.
* Exactly **one** push per circle per day. De-duplication lives in the database
  (a unique key on the send log), not in memory — a restart does not send a
  second notification.
* A push body contains the prompt only. It never contains post content.
* A subscription the push service reports as `404`/`410` is dead and is deleted;
  a subscription that fails transiently (`429`, `5xx`, network) is kept and
  retried later.

---

## 9. Circle lifecycle

```
        create ──► active ──► owner leaves ──► succession offer (48 h)
                       │                              │
                       │                              ├─ accepted ─► new owner
                       │                              └─ declined/timed out ─► next in ladder
                       │
                       ├─ member leaves ──► seat held 24 h ──► rejoin (allowed) ──► active
                       │                              └─ hold expired ──► seat free
                       │
                       ├─ member removed ──► final, no rejoin, seat freed immediately
                       │
                       ├─ quiet 5 days ──► warning to the members
                       ├─ quiet 7 days ──► circle dissolved, tombstone kept 30 days
                       └─ owner closes it ──► circle closed, tombstone kept 30 days
```

* **Leaving is soft.** The seat is held for 24 hours so a member can come back
  without an invite.
* **Removal is hard.** A removed member can never rejoin and the seat is freed
  at once.
* **Succession is a ladder.** When the owner leaves, the offer goes to the
  longest-standing member; if it is declined or times out (48 h), it moves to
  the next member in order. The departing owner may reclaim the circle for 24
  hours; after that, succession is final.
* **Dissolution is not deletion.** A dissolved or closed circle leaves a
  tombstone for 30 days so the people in it can see what happened and the
  service can answer "was this circle here?".

---

## 10. Security model

* **Passkeys only.** No passwords are stored, hashed or forgotten. WebAuthn
  ceremonies are bound to `RP_ID` and an origin allow-list.
* **Sessions** are server-side, signed with `SESSION_SECRET`, and delivered as
  a `HttpOnly`, `SameSite=Lax` cookie (`Secure` in production).
* **CSRF** — state-changing requests require the `x-csrf-token` header and an
  allow-listed `Origin`.
* **Rate limiting** on the sensitive endpoints (registration, assertion,
  posting, invites) via `@fastify/rate-limit`.
* **Security headers** via `@fastify/helmet`: a strict CSP (no third-party
  scripts, no inline script, no `unsafe-eval`), HSTS, `X-Content-Type-Options:
  nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`.
* **No third-party content at all.** No CDN, no analytics, no fonts from
  anywhere else, no ad network, no social widget. The service worker caches
  the static shell only.
* **Invite tokens** are 128 bits from the CSPRNG, stored as a SHA-256 hash,
  compared in constant time, and never written to a log line.
* **Operator access** uses hashed tokens (`OPERATOR_TOKEN_HASHES`); with none
  configured the support endpoints refuse every request.
* **Logs never contain user content.** No post bodies, no invite tokens, no
  session ids. Push failures log only the endpoint *host* and a status code.
* **No biometrics leave the device.** The authenticator keeps the private key;
  the server only sees a public credential and a signature.
* **The database** is reachable only inside the compose network; in production
  it is encrypted at rest and uses TLS in transit.

---

## 11. Privacy stance

These are product decisions, not implementation details:

* **No ads.** Ever. There is no ad slot and no ad identifier in the database.
* **No tracking.** No third-party analytics, no pixels, no fingerprinting, no
  cross-site identifiers. The app's own logs are operational only.
* **No personal data required.** A member is a username, a public key and a
  membership. There is no e-mail address, no phone number, no real name and no
  location.
* **Content is ephemeral.** A post is deleted 24 hours after it was written, by
  the scheduler, not by the reader.
* **Data minimisation in backups.** Backups are encrypted and retained for a
  disclosed period (30 days by default); a restore replays the same deletion
  rules.
* **Export and deletion.** A member can export their data and delete their
  account; deletion removes their posts, memberships and push subscriptions.
* **Cookies** are functional only: one session cookie, no advertising cookie,
  no consent banner needed because nothing is tracked.

---

## 12. Accessibility and browsers

* Semantic HTML, visible focus rings, `aria-label` on every icon-only control,
  keyboard-operable everywhere, and a skip link to the main region.
* Colour contrast meets WCAG 2.1 AA; light and dark themes follow the system
  setting (`color-scheme: dark light`).
* Motion respects `prefers-reduced-motion`.
* Target sizes are at least 44 × 44 px, and the layout works down to a 320 px
  viewport.
* Screen-reader announcements when a post is submitted or expires.
* **Supported browsers:** the last two versions of Chrome, Edge, Firefox and
  Safari, plus iOS Safari. WebAuthn and service workers are required; the app
  degrades gracefully (no push, in-app prompts) when push is unavailable.

---

## 13. Tests

```bash
npm test              # unit + integration
npm run test:unit
npm run test:integration
npm run test:e2e
```

| Suite | What it proves |
| --- | --- |
| `tests/unit` | The pure rules: username validation, invite expiry, seat holds, rejoin rules, succession ladders, feed visibility, prompt selection. A fake clock (`fixedClock`) makes time explicit. |
| `tests/integration` | The real rules against a real PostgreSQL: migrations, membership transitions, succession, the scheduler's duties, the one-push-per-day guarantee. |
| `tests/e2e` | Playwright browser flows: sign up with a passkey, join a circle, post, see the feed, leave and rejoin. |
| `tests/security` | The regression suite: CSRF, origin checks, rate limits, token handling, header hygiene, IDOR attempts. |

**Time travel.** The integration tests can move the clock
(`ALLOW_TEST_CLOCK=true`) to assert things like "after 25 hours the post is
gone", "after 25 hours the seat hold has expired", "after 49 hours the
succession offer has timed out". The config refuses to start with the test
clock enabled in `production`.

The integration tests need a reachable PostgreSQL; point `DATABASE_URL` at one
(a throwaway database is fine) and let the suite create its own schema.

---

## 14. CI/CD

* **CI** (`.github/workflows/ci.yml`): install → typecheck → build the image →
  unit tests → integration tests against a PostgreSQL service container → e2e
  against the Compose stack → upload the artefacts. Every push and every pull
  request runs it.
* **Deploy** (`.github/workflows/deploy.yml`): staging on merge to the default
  branch, production on a tagged release. The pipeline builds the image once,
  promotes that image, runs the migrations as a job before the new API starts,
  and rolls back to the previous image if the health check does not pass.

---

## 15. Deployment

Three environments, one stack, three sets of secrets.

| | Development | Staging | Production |
| --- | --- | --- | --- |
| URL | `http://localhost:8080` | `staging.example.com` | `example.com` |
| TLS | plain HTTP | Caddy ACME | Caddy ACME (HSTS) |
| Database | local container | managed PostgreSQL | managed PostgreSQL, single region, encrypted at rest, TLS |
| `SESSION_COOKIE_SECURE` | `false` | `true` | `true` |
| `ALLOW_TEST_CLOCK` | `true` in CI | `false` | `false` |
| Backups | none | daily, 7 days | daily, 30 days, encrypted |
| Scaling | one instance | one instance | one region, stateless API, several workers |

Production checklist:

1. `SESSION_SECRET` is set to a fresh random value (32+ bytes) and is not the
   example placeholder.
2. `SESSION_COOKIE_SECURE=true`, `ALLOWED_ORIGINS` contains only the real
   origins, `RP_ID`/`PUBLIC_URL` match the production domain.
3. `ALLOW_TEST_CLOCK` is **not** set (the process refuses to start if it is).
4. `DATABASE_SSL=true`, the database is not reachable from the public internet,
   and backups are on and restore-tested.
5. VAPID keys are set (or push is deliberately left off).
6. `OPERATOR_TOKEN_HASHES` is set if the support surface should be reachable.

The API and the workers are stateless, so they scale horizontally; the daily
push is de-duplicated in the database, so running two schedulers does not send
two notifications.

---

## 16. Operations

* **Health**: `GET /healthz` (liveness) and `GET /readyz` (readiness, checks
  the database). The Compose health checks and the deploy pipeline use them.
* **Logs**: structured JSON on stdout, one line per event, with request id,
  service name and level. Secrets, tokens, post bodies and push subscription
  URLs are redacted at the logger, not at the call sites.
* **Metrics**: the scheduler reports a tick summary (`purgedPosts`,
  `expiredInvites`, `releasedSeats`, `successionAdvanced`, `warningsSent`,
  `circlesDissolved`, …) on every tick; the push reports `sent` / `failed` /
  `gone` / `skipped`.
* **Migrations**: forward-only, applied in order, each file idempotent where it
  can be. Roll back by deploying the previous image; migrations are written to
  be backward-compatible with the previous release for exactly that reason.

---

## 17. Legal review checklist

The product makes privacy promises; a lawyer has to confirm them before a
public launch. This is the list to walk through — **none of it is a substitute
for that review**:

* [ ] Privacy policy: what is collected (a username and a public key), what is
      not (no e-mail, no phone, no name), how long it is kept (24 h for posts,
      30 days for report snapshots), and who can see it (only circle members).
* [ ] Terms of service and acceptable use: the 24-hour post life, the circle
      size, the reporting flow, what happens when a member is removed.
* [ ] Cookie/consent analysis: one functional session cookie; state explicitly
      that no consent banner is required and why.
* [ ] Data-processing agreements with the hosting provider and the push
      services (FCM, Mozilla, Apple act as processors for push delivery).
* [ ] Age policy: an age floor (16+), and the decision on whether to verify it.
* [ ] GDPR / UK GDPR: the lawful basis for processing, the data-subject
      rights (access, export, erasure — the API supports both), the retention
      schedule, and the processor register.
* [ ] Data residency: which region the database and the backups live in.
* [ ] Encryption: at rest and in transit, and the key-management story.
* [ ] Breach notification: the process and the clock (72 hours under GDPR).
* [ ] Accessibility statement: WCAG 2.1 AA conformance, published.
* [ ] App-store review: the PWA's store metadata, the permission prompts and
      the privacy nutrition label.
* [ ] IP takedown and abuse handling: the report queue, an operator runbook and
      a response-time commitment.

---

## 18. Open decisions

These are decisions the MVP made a default for, and the place to change them.
Each one is a single environment variable, so nothing is hard-coded.

| Decision | Default | Change |
| --- | --- | --- |
| Maximum circle size | 5 members | `MAX_CIRCLE_MEMBERS` |
| Post lifetime | 24 h | `POST_TTL_HOURS` |
| Post length | 1 000 characters | `MAX_POST_CHARS` |
| Invite lifetime | 7 days | `INVITE_TTL_HOURS` |
| Seat hold after leaving | 24 h | `SEAT_HOLD_HOURS` |
| Owner reclaim window | 24 h | `OWNER_RECLAIM_HOURS` |
| Succession timeout | 48 h | `SUCCESSION_TIMEOUT_HOURS` |
| Quiet-circle warning / dissolution | 5 days / 7 days | `CIRCLE_WARNING_HOUR`, `CIRCLE_INACTIVITY_HOURS` |
| Report snapshot retention | 30 days | `REPORT_RETENTION_DAYS` |
| Daily push time | 18:00 local, ±45 min | `DAILY_PUSH_LOCAL_HOUR`, `DAILY_PUSH_JITTER_MINUTES` |
| Session lifetime | 7 days | `SESSION_TTL_HOURS` |
| Backup retention | 30 days | infrastructure configuration |
| Age floor | 16+ | legal decision, not a constant |
| Whether a removed member keeps their old posts visible | redacted | product decision |

---

## 19. Non-goals for the Clique MVP

Deliberately **not** in this release — the point of a small circle is what you
leave out:

* Public profiles, hashtags, follower counts, likes, comments threads.
* Direct messages, group DMs, or any way to reach a member outside the circle.
* Media uploads (photos, video, audio) and file attachments.
* An algorithm, an engagement ranking, an infinite feed, a "trending" surface.
* Ads, sponsored content, promoted posts, affiliate links.
* Analytics dashboards, A/B testing frameworks, third-party scripts.
* E-mail or SMS notifications, and a phone number in the data model.
* Multi-region, multi-language, or a native mobile app.

---

*LumiGreet — a small circle, one thing a day. Private, unlicensed, and for the
people you already know.*
