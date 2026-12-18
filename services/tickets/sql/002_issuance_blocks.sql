-- A durable fence prevents a delayed issuance from racing a refund.
CREATE TABLE IF NOT EXISTS ticket_issuance_blocks (
    order_id UUID PRIMARY KEY,
    hold_id UUID NOT NULL,
    charge_id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
