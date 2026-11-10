-- =============================================================================
-- LumiGreet — 001_initial.sql
-- Initial schema for the Clique MVP.
--
-- Target: PostgreSQL 16 (see compose.yaml / infra/compose.production.yaml).
-- Applied by the idempotent migration runner in backend/src/db.ts, which reads
-- backend/migrations/*.sql in filename order and records applied versions in
-- schema_migrations. Every statement below is safe to re-run.
--
-- Privacy notes (the product collects no name, email, phone or location and
-- stores no biometric data):
--   * passkey public keys only — no biometric templates, ever;
--   * invite tokens are stored as SHA-256 hashes only, never in clear text;
--   * sessions are stored as hashes of the cookie value;
--   * nothing in this schema needs a real name, an e-mail address or a
--     location. A user is a username and a passkey.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- users
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  -- 3-20 characters, letters/digits/underscore (enforced in SQL as well as in
  -- backend/src/domain.ts). Uniqueness is case-insensitive.
  username           text        NOT NULL,
  username_lower     text        GENERATED ALWAYS AS (lower(username)) STORED,
  terms_version      text        NOT NULL,
  confirmed_adult_at timestamptz NOT NULL,
  is_test            boolean     NOT NULL DEFAULT false,
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT users_username_format CHECK (username ~ '^[A-Za-z0-9_]{3,20}$'),
  CONSTRAINT users_terms_version_present CHECK (length(terms_version) > 0)
);

CREATE UNIQUE INDEX IF NOT EXISTS users_username_lower_key ON users (username_lower);
CREATE INDEX IF NOT EXISTS users_is_test_idx ON users (is_test) WHERE is_test;

-- -----------------------------------------------------------------------------
-- credentials (passkeys)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS credentials (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id        uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  credential_id  text        NOT NULL,
  public_key     bytea       NOT NULL,
  counter        bigint      NOT NULL DEFAULT 0,
  transports     text[]      NOT NULL DEFAULT '{}',
  device_type    text,
  backed_up      boolean     NOT NULL DEFAULT false,
  created_at     timestamptz NOT NULL DEFAULT now(),
  last_used_at   timestamptz,
  revoked_at     timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS credentials_credential_id_key ON credentials (credential_id);
CREATE INDEX IF NOT EXISTS credentials_user_idx ON credentials (user_id);

-- -----------------------------------------------------------------------------
-- sessions (rotated, hashed cookie values — never stored in clear text)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sessions (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  token_hash  bytea       NOT NULL,
  csrf_secret text        NOT NULL,
  user_agent  text,
  created_at  timestamptz NOT NULL DEFAULT now(),
  expires_at  timestamptz NOT NULL,
  last_seen_at timestamptz,
  revoked_at  timestamptz,
  rotated_at  timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS sessions_token_hash_key ON sessions (token_hash);
CREATE INDEX IF NOT EXISTS sessions_user_idx ON sessions (user_id);
CREATE INDEX IF NOT EXISTS sessions_expiry_idx ON sessions (expires_at) WHERE revoked_at IS NULL;

-- -----------------------------------------------------------------------------
-- circles
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS circles (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name                   text        NOT NULL,
  owner_user_id          uuid        REFERENCES users (id) ON DELETE SET NULL,
  status                 text        NOT NULL DEFAULT 'active',
  max_members            integer     NOT NULL DEFAULT 5,
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  last_activity_at       timestamptz NOT NULL DEFAULT now(),
  -- owner-departure reclaim window (24h) and the ladder that follows it
  reclaim_until          timestamptz,
  -- day-5 inactivity warning and the day-7 dissolution it precedes
  dissolution_warning_at timestamptz,
  -- closure bookkeeping; the tombstone is temporary and content-free
  closed_at              timestamptz,
  closed_reason          text,
  tombstone              jsonb,
  tombstone_expires_at   timestamptz,
  CONSTRAINT circles_status_check CHECK (status IN ('active', 'succession', 'dissolving', 'closed')),
  CONSTRAINT circles_max_members_check CHECK (max_members BETWEEN 1 AND 5)
);

CREATE INDEX IF NOT EXISTS circles_status_idx ON circles (status);
CREATE INDEX IF NOT EXISTS circles_activity_idx ON circles (last_activity_at);
CREATE INDEX IF NOT EXISTS circles_owner_idx ON circles (owner_user_id);

-- -----------------------------------------------------------------------------
-- memberships
-- -----------------------------------------------------------------------------
-- seat_status explains the seat accounting:
--   occupied — holds a seat (active member)
--   held     — the member left; the seat is held for 24h so they can rejoin
--   open     — the seat is free (member was removed, or a hold expired)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS memberships (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  circle_id       uuid        NOT NULL REFERENCES circles (id) ON DELETE CASCADE,
  user_id         uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  role            text        NOT NULL DEFAULT 'member',
  status          text        NOT NULL DEFAULT 'active',
  seat_status     text        NOT NULL DEFAULT 'occupied',
  joined_at       timestamptz NOT NULL DEFAULT now(),
  left_at         timestamptz,
  removed_at      timestamptz,
  seat_held_until timestamptz,
  rejoin_allowed  boolean     NOT NULL DEFAULT true,
  last_active_at  timestamptz,
  CONSTRAINT memberships_role_check CHECK (role IN ('owner', 'member')),
  CONSTRAINT memberships_status_check CHECK (status IN ('active', 'left', 'removed')),
  CONSTRAINT memberships_seat_status_check CHECK (seat_status IN ('occupied', 'held', 'open')),
  CONSTRAINT memberships_circle_user_key UNIQUE (circle_id, user_id)
);

CREATE INDEX IF NOT EXISTS memberships_circle_idx ON memberships (circle_id);
CREATE INDEX IF NOT EXISTS memberships_user_idx ON memberships (user_id);
CREATE INDEX IF NOT EXISTS memberships_active_idx ON memberships (circle_id) WHERE status = 'active';
CREATE INDEX IF NOT EXISTS memberships_seat_hold_idx ON memberships (seat_held_until) WHERE seat_status = 'held';

-- -----------------------------------------------------------------------------
-- invites (single use, 128-bit URL-safe token, stored as a hash only)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS invites (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  circle_id           uuid        NOT NULL REFERENCES circles (id) ON DELETE CASCADE,
  created_by_user_id  uuid        REFERENCES users (id) ON DELETE SET NULL,
  token_hash          bytea       NOT NULL,
  status              text        NOT NULL DEFAULT 'pending',
  created_at          timestamptz NOT NULL DEFAULT now(),
  expires_at          timestamptz NOT NULL,
  accepted_at         timestamptz,
  accepted_by_user_id uuid        REFERENCES users (id) ON DELETE SET NULL,
  CONSTRAINT invites_status_check CHECK (status IN ('pending', 'accepted', 'expired', 'revoked'))
);

-- Only the SHA-256 hash is persisted: the clear token exists exactly once, in
-- the invite link handed to the member, and is never written to a log.
CREATE UNIQUE INDEX IF NOT EXISTS invites_token_hash_key ON invites (token_hash);
CREATE INDEX IF NOT EXISTS invites_circle_idx ON invites (circle_id);
CREATE INDEX IF NOT EXISTS invites_pending_expiry_idx ON invites (expires_at) WHERE status = 'pending';

-- -----------------------------------------------------------------------------
-- prompts (one per circle per day)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS prompts (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  circle_id   uuid        NOT NULL REFERENCES circles (id) ON DELETE CASCADE,
  prompt_date date        NOT NULL,
  body        text        NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT prompts_circle_date_key UNIQUE (circle_id, prompt_date)
);

CREATE INDEX IF NOT EXISTS prompts_date_idx ON prompts (prompt_date);

-- -----------------------------------------------------------------------------
-- posts (plain text, expire exactly 24 hours after they are written)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS posts (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  circle_id  uuid        NOT NULL REFERENCES circles (id) ON DELETE CASCADE,
  user_id    uuid        REFERENCES users (id) ON DELETE CASCADE,
  body       text        NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz,
  deleted_at timestamptz,
  CONSTRAINT posts_body_length CHECK (char_length(body) BETWEEN 1 AND 1000)
);

CREATE INDEX IF NOT EXISTS posts_circle_created_idx ON posts (circle_id, created_at DESC);
CREATE INDEX IF NOT EXISTS posts_expires_idx ON posts (expires_at);
CREATE INDEX IF NOT EXISTS posts_user_idx ON posts (user_id);

-- -----------------------------------------------------------------------------
-- helped (the single "this helped me" reaction)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS helped (
  post_id    uuid        NOT NULL REFERENCES posts (id) ON DELETE CASCADE,
  user_id    uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT helped_pk PRIMARY KEY (post_id, user_id)
);

CREATE INDEX IF NOT EXISTS helped_user_idx ON helped (user_id);

-- -----------------------------------------------------------------------------
-- reports (operator-only snapshot of the reported content, 30-day retention)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS reports (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  circle_id           uuid        NOT NULL REFERENCES circles (id) ON DELETE CASCADE,
  post_id             uuid        REFERENCES posts (id) ON DELETE SET NULL,
  reporter_user_id    uuid        REFERENCES users (id) ON DELETE SET NULL,
  reason              text        NOT NULL,
  note                text,
  status              text        NOT NULL DEFAULT 'open',
  snapshot            jsonb,
  snapshot_expires_at timestamptz,
  created_at          timestamptz NOT NULL DEFAULT now(),
  resolved_at         timestamptz,
  CONSTRAINT reports_status_check CHECK (status IN ('open', 'reviewing', 'resolved', 'dismissed'))
);

CREATE INDEX IF NOT EXISTS reports_circle_idx ON reports (circle_id);
CREATE INDEX IF NOT EXISTS reports_snapshot_expiry_idx ON reports (snapshot_expires_at) WHERE snapshot IS NOT NULL;

-- -----------------------------------------------------------------------------
-- succession_offers (the owner-departure ladder)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS succession_offers (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  circle_id         uuid        NOT NULL REFERENCES circles (id) ON DELETE CASCADE,
  candidate_user_id uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  step              integer     NOT NULL,
  status            text        NOT NULL DEFAULT 'pending',
  created_at        timestamptz NOT NULL DEFAULT now(),
  expires_at        timestamptz NOT NULL,
  responded_at      timestamptz,
  CONSTRAINT succession_offers_status_check CHECK (status IN ('pending', 'accepted', 'declined', 'expired')),
  CONSTRAINT succession_offers_circle_step_key UNIQUE (circle_id, step)
);

CREATE INDEX IF NOT EXISTS succession_offers_pending_idx ON succession_offers (expires_at) WHERE status = 'pending';

-- -----------------------------------------------------------------------------
-- push_subscriptions (Web Push / VAPID)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS push_subscriptions (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  endpoint     text        NOT NULL,
  p256dh       text        NOT NULL,
  auth         text        NOT NULL,
  user_agent   text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  last_used_at timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS push_subscriptions_endpoint_key ON push_subscriptions (endpoint);
CREATE INDEX IF NOT EXISTS push_subscriptions_user_idx ON push_subscriptions (user_id);

-- -----------------------------------------------------------------------------
-- events (audit trail + scheduler idempotency keys)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS events (
  id         bigserial PRIMARY KEY,
  type       text        NOT NULL,
  circle_id  uuid,
  user_id    uuid,
  dedupe_key text,
  payload    jsonb       NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS events_type_created_idx ON events (type, created_at DESC);
CREATE INDEX IF NOT EXISTS events_circle_idx ON events (circle_id, created_at DESC);
-- Scheduler work is idempotent through this key: one daily push per local day,
-- one dissolution warning per circle, and so on.
CREATE UNIQUE INDEX IF NOT EXISTS events_dedupe_key_key ON events (dedupe_key) WHERE dedupe_key IS NOT NULL;

-- -----------------------------------------------------------------------------
-- shared helper functions
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger AS $$
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS users_set_updated_at ON users;
CREATE TRIGGER users_set_updated_at BEFORE UPDATE ON users
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS circles_set_updated_at ON circles;
CREATE TRIGGER circles_set_updated_at BEFORE UPDATE ON circles
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- A post expires exactly 24 hours after it was written.
CREATE OR REPLACE FUNCTION posts_set_expiry() RETURNS trigger AS $$
BEGIN
  IF NEW.expires_at IS NULL THEN
    NEW.expires_at := NEW.created_at + interval '24 hours';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS posts_set_expiry ON posts;
CREATE TRIGGER posts_set_expiry BEFORE INSERT ON posts
  FOR EACH ROW EXECUTE FUNCTION posts_set_expiry();

-- An unused invite expires seven days after it was issued.
CREATE OR REPLACE FUNCTION invites_set_expiry() RETURNS trigger AS $$
BEGIN
  IF NEW.expires_at IS NULL THEN
    NEW.expires_at := NEW.created_at + interval '7 days';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS invites_set_expiry ON invites;
CREATE TRIGGER invites_set_expiry BEFORE INSERT ON invites
  FOR EACH ROW EXECUTE FUNCTION invites_set_expiry();

-- A report snapshot is kept for 30 days, then purged.
CREATE OR REPLACE FUNCTION reports_set_snapshot_expiry() RETURNS trigger AS $$
BEGIN
  IF NEW.snapshot IS NOT NULL AND NEW.snapshot_expires_at IS NULL THEN
    NEW.snapshot_expires_at := NEW.created_at + interval '30 days';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS reports_set_snapshot_expiry ON reports;
CREATE TRIGGER reports_set_snapshot_expiry BEFORE INSERT ON reports
  FOR EACH ROW EXECUTE FUNCTION reports_set_snapshot_expiry();

-- Human activity keeps a circle alive; publishing a daily prompt deliberately
-- does not, otherwise a circle could never dissolve.
CREATE OR REPLACE FUNCTION touch_circle_activity() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    UPDATE circles SET last_activity_at = now() WHERE id = OLD.circle_id;
    RETURN OLD;
  END IF;
  UPDATE circles SET last_activity_at = now() WHERE id = NEW.circle_id;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS posts_touch_activity ON posts;
CREATE TRIGGER posts_touch_activity AFTER INSERT ON posts
  FOR EACH ROW EXECUTE FUNCTION touch_circle_activity();

DROP TRIGGER IF EXISTS memberships_touch_activity ON memberships;
CREATE TRIGGER memberships_touch_activity AFTER INSERT OR UPDATE OR DELETE ON memberships
  FOR EACH ROW EXECUTE FUNCTION touch_circle_activity();

-- A Clique holds at most five seats (occupied + held).
CREATE OR REPLACE FUNCTION enforce_circle_seat_limit() RETURNS trigger AS $$
DECLARE
  seats_used integer;
  seat_cap  integer;
BEGIN
  SELECT max_members INTO seat_cap FROM circles WHERE id = NEW.circle_id FOR UPDATE;
  IF seat_cap IS NULL THEN
    RETURN NEW;
  END IF;
  SELECT count(*) INTO seats_used
    FROM memberships
   WHERE circle_id = NEW.circle_id
     AND seat_status IN ('occupied', 'held');
  IF seats_used > seat_cap THEN
    RAISE EXCEPTION 'circle % has no free seat', NEW.circle_id USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS memberships_seat_limit ON memberships;
CREATE TRIGGER memberships_seat_limit AFTER INSERT OR UPDATE OF seat_status ON memberships
  FOR EACH ROW EXECUTE FUNCTION enforce_circle_seat_limit();

-- -----------------------------------------------------------------------------
-- convenience view: seat accounting per circle
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW circle_seats AS
SELECT c.id                                        AS circle_id,
       c.max_members                              AS max_members,
       count(m.id) FILTER (WHERE m.seat_status IN ('occupied', 'held'))::integer AS seats_used,
       count(m.id) FILTER (WHERE m.status = 'active')::integer                  AS active_members
  FROM circles c
  LEFT JOIN memberships m ON m.circle_id = c.id
 GROUP BY c.id, c.max_members;
