-- Baseline PostgreSQL do broker (equivale às migrations SQLite 001-004).

CREATE TABLE IF NOT EXISTS broker_subscriptions (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    service TEXT NOT NULL,
    topic TEXT NOT NULL,
    url TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
    UNIQUE (service, topic, url)
);

CREATE TABLE IF NOT EXISTS broker_events (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE,
    topic TEXT NOT NULL,
    payload TEXT NOT NULL,
    correlation_id TEXT,
    created_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
);

CREATE TABLE IF NOT EXISTS broker_deliveries (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id BIGINT NOT NULL REFERENCES broker_events(id),
    subscription_id BIGINT NOT NULL REFERENCES broker_subscriptions(id),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'delivered', 'dlq')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    last_error TEXT,
    delivered_at TEXT,
    created_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
    lease_token TEXT,
    UNIQUE (event_id, subscription_id)
);

CREATE INDEX IF NOT EXISTS idx_broker_deliveries_pending
ON broker_deliveries (status, next_attempt_at);

CREATE INDEX IF NOT EXISTS idx_broker_deliveries_lease
ON broker_deliveries (status, lease_token);
