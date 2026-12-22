-- Preserve the provider on existing deliveries so simulation cannot consume SES work.
ALTER TABLE notification_email_delivery
    ADD COLUMN IF NOT EXISTS provider TEXT NOT NULL DEFAULT 'ses';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'notification_email_provider_check'
                   AND conrelid = 'notification_email_delivery'::regclass) THEN
        ALTER TABLE notification_email_delivery
            ADD CONSTRAINT notification_email_provider_check CHECK (provider IN ('ses', 'simulated'));
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS notification_email_provider_due_idx
    ON notification_email_delivery(provider, next_attempt_at, message_id)
    WHERE status IN ('PENDING', 'CLAIMED');

CREATE TABLE IF NOT EXISTS notification_simulated_email (
    message_id UUID PRIMARY KEY REFERENCES notification_messages(message_id) ON DELETE CASCADE,
    provider_message_id TEXT NOT NULL UNIQUE,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
