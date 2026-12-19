CREATE TABLE IF NOT EXISTS notification_redactions (
    order_id UUID PRIMARY KEY,
    redacted_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS notification_cancellations (
    order_id UUID PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS notification_messages (
    message_id UUID PRIMARY KEY,
    message_key TEXT NOT NULL UNIQUE,
    order_id UUID NOT NULL,
    user_id UUID NOT NULL,
    event_id UUID NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('confirmation','cancellation','reminder')),
    recipient_email TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    fingerprint CHAR(64) NOT NULL,
    sent_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS notification_messages_user_idx ON notification_messages(user_id,sent_at);
CREATE TABLE IF NOT EXISTS notification_reminders (
    order_id UUID PRIMARY KEY,
    user_id UUID NOT NULL,
    event_id UUID NOT NULL,
    due_at TIMESTAMPTZ NOT NULL,
    event_starts_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PENDING','SENT','CANCELLED')),
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    attempts INTEGER NOT NULL DEFAULT 0,
    lease_token UUID,
    lease_until TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS notification_reminders_due_idx ON notification_reminders(next_attempt_at,due_at) WHERE status='PENDING';
