ALTER TABLE ticket_inventory ADD COLUMN IF NOT EXISTS price_minor BIGINT CHECK (price_minor > 0);
ALTER TABLE ticket_inventory ADD COLUMN IF NOT EXISTS currency CHAR(3) CHECK (currency ~ '^[A-Z]{3}$');
