ALTER TABLE ticket_holds ADD COLUMN IF NOT EXISTS payment_charge_id UUID;
CREATE UNIQUE INDEX IF NOT EXISTS ticket_holds_payment_charge_unique ON ticket_holds(payment_charge_id) WHERE payment_charge_id IS NOT NULL;
