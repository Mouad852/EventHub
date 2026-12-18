-- New event timestamps must reflect insertion time, including after remote calls.
-- Existing timestamps are retained unchanged for auditability.
ALTER TABLE order_events ALTER COLUMN occurred_at SET DEFAULT clock_timestamp();
CREATE INDEX IF NOT EXISTS order_events_type_time_idx ON order_events(event_type, occurred_at, order_id);
