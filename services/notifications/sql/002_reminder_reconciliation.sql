ALTER TABLE notification_reminders ADD COLUMN IF NOT EXISTS reconcile_after TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp();
ALTER TABLE notification_reminders ADD COLUMN IF NOT EXISTS reconcile_token UUID;
ALTER TABLE notification_reminders ADD COLUMN IF NOT EXISTS reconcile_lease_until TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS notification_reminders_reconcile_idx ON notification_reminders(reconcile_after) WHERE status='PENDING';
