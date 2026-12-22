CREATE TABLE IF NOT EXISTS notification_email_delivery (
    message_id UUID PRIMARY KEY REFERENCES notification_messages(message_id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','CLAIMED','SENDING','ACCEPTED','CANCELLED','REVIEW')),
    lease_token UUID,
    lease_until TIMESTAMPTZ,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    provider_message_id TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS notification_email_due_idx
    ON notification_email_delivery(next_attempt_at, message_id) WHERE status IN ('PENDING','CLAIMED');
