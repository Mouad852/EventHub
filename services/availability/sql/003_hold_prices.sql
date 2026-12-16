ALTER TABLE ticket_holds ADD COLUMN IF NOT EXISTS unit_price_minor BIGINT CHECK (unit_price_minor > 0);
ALTER TABLE ticket_holds ADD COLUMN IF NOT EXISTS currency CHAR(3) CHECK (currency ~ '^[A-Z]{3}$');
