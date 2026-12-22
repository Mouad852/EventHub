CREATE TABLE IF NOT EXISTS notification_email_review_audit (
    audit_id UUID PRIMARY KEY,
    message_id UUID NOT NULL REFERENCES notification_email_delivery(message_id) ON DELETE CASCADE,
    administrator_id UUID NOT NULL,
    previous_status TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('retry', 'accepted', 'cancel')),
    reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS notification_email_review_history_idx
    ON notification_email_review_audit(message_id, created_at DESC);
