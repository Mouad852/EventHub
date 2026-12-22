CREATE TABLE IF NOT EXISTS projection_ticket_events (
    ticket_id UUID NOT NULL,
    revision INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL,
    PRIMARY KEY(ticket_id,revision)
);
CREATE TABLE IF NOT EXISTS projection_tickets (
    ticket_id UUID PRIMARY KEY,
    order_id UUID,
    status TEXT CHECK (status IS NULL OR status IN ('ISSUED','CHECKED_IN','CANCELLED')),
    redacted BOOLEAN NOT NULL DEFAULT FALSE,
    applied_revision INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS projection_tickets_order_idx ON projection_tickets(order_id);
