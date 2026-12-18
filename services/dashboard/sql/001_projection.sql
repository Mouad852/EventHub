CREATE TABLE IF NOT EXISTS projection_messages (
    event_id TEXT PRIMARY KEY,
    digest CHAR(64) NOT NULL
);
CREATE TABLE IF NOT EXISTS projection_order_events (
    order_id UUID NOT NULL,
    revision INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL,
    PRIMARY KEY(order_id,revision)
);
CREATE TABLE IF NOT EXISTS projection_orders (
    order_id UUID PRIMARY KEY,
    event_id UUID,
    quantity INTEGER,
    unit_price_minor BIGINT,
    currency TEXT,
    confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    refunded BOOLEAN NOT NULL DEFAULT FALSE,
    cancelled BOOLEAN NOT NULL DEFAULT FALSE,
    redacted BOOLEAN NOT NULL DEFAULT FALSE,
    applied_revision INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS projection_orders_event_idx ON projection_orders(event_id);
CREATE TABLE IF NOT EXISTS projection_inventory (
    ticket_type_id UUID PRIMARY KEY,
    event_id UUID NOT NULL,
    capacity INTEGER,
    revision BIGINT NOT NULL,
    deleted BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE TABLE IF NOT EXISTS projection_holds (
    hold_id UUID PRIMARY KEY,
    ticket_type_id UUID NOT NULL,
    quantity INTEGER,
    status TEXT,
    expires_at TIMESTAMPTZ,
    revision BIGINT NOT NULL,
    deleted BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS projection_holds_type_idx ON projection_holds(ticket_type_id);
