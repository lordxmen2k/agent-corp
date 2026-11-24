-- NimbusDesk — the data model.
--
-- Three tables: the customers, the subscriptions they are on, and the audit
-- log. The app in nimbusdesk-app.js keeps the same three shapes in the
-- browser's localStorage; this file is the shape a server would use.
--
-- Prices are held in CENTS, never in floating point dollars: a seat on the
-- Team plan is 2900 cents and on the Scale plan 9900 cents.

PRAGMA foreign_keys = ON;

CREATE TABLE customers (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    email           TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'archived')),
    created_at      TEXT NOT NULL,
    archived_at     TEXT NULL
);

CREATE TABLE subscriptions (
    id              TEXT PRIMARY KEY,
    customer_id     TEXT NOT NULL REFERENCES customers (id) ON DELETE CASCADE,
    plan            TEXT NOT NULL
                    CHECK (plan IN ('Starter', 'Team', 'Scale')),
    seats           INTEGER NOT NULL CHECK (seats >= 1),
    monthly_cents   INTEGER NOT NULL CHECK (monthly_cents >= 0),
    started_at      TEXT NOT NULL,
    ended_at        TEXT NULL
);

CREATE TABLE audit_log (
    id              TEXT PRIMARY KEY,
    customer_id     TEXT NULL REFERENCES customers (id) ON DELETE SET NULL,
    action          TEXT NOT NULL,
    detail          TEXT NOT NULL,
    at              TEXT NOT NULL
);

-- The customers a support agent works with, and the ones that have left.
CREATE INDEX customers_status_idx ON customers (status);

-- One customer has one live subscription; the history is kept by ended_at.
CREATE INDEX subscriptions_customer_idx ON subscriptions (customer_id, ended_at);

-- The audit log is read newest first.
CREATE INDEX audit_log_at_idx ON audit_log (at DESC);
