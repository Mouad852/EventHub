CREATE TABLE IF NOT EXISTS refunds (
    refund_id UUID PRIMARY KEY,
    idempotency_key VARCHAR(128) NOT NULL UNIQUE,
    charge_id UUID NOT NULL UNIQUE REFERENCES charges(charge_id),
    status TEXT NOT NULL CHECK (status IN ('SUCCEEDED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
