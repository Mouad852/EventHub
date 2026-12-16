CREATE TABLE IF NOT EXISTS booking_sagas (
    order_id UUID PRIMARY KEY,
    stage TEXT NOT NULL,
    context JSONB NOT NULL DEFAULT '{}'::jsonb,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    last_error TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS booking_sagas_ready_idx ON booking_sagas(next_attempt_at) WHERE stage NOT IN ('COMPLETED','CANCELLED');
