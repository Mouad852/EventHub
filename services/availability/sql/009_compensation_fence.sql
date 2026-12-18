-- Fence allocation before refunding a paid booking whose commit failed.
ALTER TABLE ticket_holds ADD COLUMN IF NOT EXISTS compensation_pending BOOLEAN NOT NULL DEFAULT FALSE;
