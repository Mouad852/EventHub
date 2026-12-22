CREATE TABLE IF NOT EXISTS notification_email_feedback (
    sns_event_id UUID PRIMARY KEY,
    message_id UUID NOT NULL REFERENCES notification_email_delivery(message_id) ON DELETE CASCADE,
    provider_message_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('Delivery','Bounce','Complaint','Reject')),
    bounce_type TEXT CHECK (bounce_type IS NULL OR bounce_type IN ('Permanent','Transient','Undetermined')),
    received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS notification_email_feedback_message_idx
    ON notification_email_feedback(message_id,received_at DESC);
CREATE TABLE IF NOT EXISTS notification_email_suppression (
    user_id UUID PRIMARY KEY,
    reason TEXT NOT NULL CHECK (reason IN ('permanent_bounce','complaint')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
