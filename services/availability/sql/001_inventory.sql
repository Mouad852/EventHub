CREATE TABLE IF NOT EXISTS ticket_inventory (
    ticket_type_id UUID PRIMARY KEY,
    event_id UUID NOT NULL,
    capacity INTEGER NOT NULL CHECK (capacity > 0)
);
CREATE TABLE IF NOT EXISTS ticket_holds (
    hold_id UUID PRIMARY KEY,
    order_id UUID NOT NULL UNIQUE,
    ticket_type_id UUID NOT NULL REFERENCES ticket_inventory(ticket_type_id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'PAYMENT_IN_PROGRESS', 'SOLD', 'EXPIRED', 'RELEASED')),
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ticket_holds_inventory_idx ON ticket_holds(ticket_type_id, status);
