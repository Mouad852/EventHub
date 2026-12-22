ALTER TABLE notification_email_suppression
    ADD COLUMN IF NOT EXISTS version UUID NOT NULL DEFAULT gen_random_uuid();

CREATE TABLE IF NOT EXISTS notification_email_suppression_audit (
    audit_id UUID PRIMARY KEY,
    user_id UUID NOT NULL,
    administrator_id UUID NOT NULL,
    previous_reason TEXT NOT NULL CHECK (previous_reason IN ('permanent_bounce','complaint')),
    previous_version UUID NOT NULL,
    reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS notification_suppression_audit_user_idx
    ON notification_email_suppression_audit(user_id,created_at DESC);
