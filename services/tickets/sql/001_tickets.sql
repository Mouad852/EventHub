CREATE TABLE IF NOT EXISTS ticket_issuances (
    order_id UUID PRIMARY KEY,
    hold_id UUID NOT NULL UNIQUE,
    charge_id UUID NOT NULL UNIQUE,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS ticket_index (
    ticket_id UUID PRIMARY KEY,
    order_id UUID NOT NULL REFERENCES ticket_issuances(order_id),
    code TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS ticket_events (
    event_id UUID PRIMARY KEY,
    ticket_id UUID NOT NULL REFERENCES ticket_index(ticket_id),
    sequence_number INTEGER NOT NULL CHECK (sequence_number > 0),
    event_type TEXT NOT NULL,
    schema_version INTEGER NOT NULL CHECK (schema_version > 0),
    payload JSONB NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (ticket_id, sequence_number)
);
