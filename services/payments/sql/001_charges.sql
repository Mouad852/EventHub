CREATE TABLE IF NOT EXISTS charges (
    charge_id UUID PRIMARY KEY,
    idempotency_key VARCHAR(128) NOT NULL UNIQUE,
    order_id UUID NOT NULL,
    amount_minor BIGINT NOT NULL CHECK (amount_minor > 0),
    currency CHAR(3) NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('SUCCEEDED', 'DECLINED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
