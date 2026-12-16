ALTER TABLE ticket_holds ADD COLUMN IF NOT EXISTS refund_id UUID;
CREATE UNIQUE INDEX IF NOT EXISTS ticket_holds_refund_unique ON ticket_holds(refund_id) WHERE refund_id IS NOT NULL;
