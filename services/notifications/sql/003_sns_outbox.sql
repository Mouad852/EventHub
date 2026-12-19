CREATE TABLE IF NOT EXISTS notification_sns_outbox (
    message_id UUID PRIMARY KEY REFERENCES notification_messages(message_id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'PUBLISHED')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    lease_token UUID,
    lease_until TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    published_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS notification_sns_outbox_due_idx
    ON notification_sns_outbox(next_attempt_at, created_at) WHERE status = 'PENDING';
