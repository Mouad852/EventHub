CREATE TABLE IF NOT EXISTS events (
    event_id UUID PRIMARY KEY,
    organizer_id UUID NOT NULL,
    title VARCHAR(200) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    venue VARCHAR(200) NOT NULL,
    city VARCHAR(100) NOT NULL,
    category VARCHAR(100) NOT NULL,
    starts_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('DRAFT','PENDING','PUBLISHED','SUSPENDED','REMOVED','CANCELLED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS events_discovery_idx ON events(status, starts_at, city, category);
ALTER TABLE ticket_inventory ADD COLUMN IF NOT EXISTS name VARCHAR(100) NOT NULL DEFAULT 'General';
