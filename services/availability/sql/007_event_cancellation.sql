CREATE TABLE IF NOT EXISTS event_cancellation_jobs (
    event_id UUID PRIMARY KEY REFERENCES events(event_id),
    status TEXT NOT NULL CHECK (status IN ('PENDING','COMPLETED')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
