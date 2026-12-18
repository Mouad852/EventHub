ALTER TABLE ticket_inventory ADD COLUMN IF NOT EXISTS projection_revision BIGINT NOT NULL DEFAULT 1;
ALTER TABLE ticket_holds ADD COLUMN IF NOT EXISTS projection_revision BIGINT NOT NULL DEFAULT 1;
CREATE TABLE IF NOT EXISTS availability_outbox (
    id BIGSERIAL PRIMARY KEY,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('inventory','hold')),
    entity_id UUID NOT NULL,
    revision BIGINT NOT NULL,
    payload JSONB NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    published_at TIMESTAMPTZ,
    UNIQUE (entity_type,entity_id,revision)
);
CREATE INDEX IF NOT EXISTS availability_outbox_pending_idx ON availability_outbox(id) WHERE published_at IS NULL;

CREATE OR REPLACE FUNCTION bump_projection_revision() RETURNS trigger AS $$
BEGIN
    NEW.projection_revision := OLD.projection_revision + 1;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS inventory_projection_revision ON ticket_inventory;
CREATE TRIGGER inventory_projection_revision BEFORE UPDATE ON ticket_inventory FOR EACH ROW EXECUTE FUNCTION bump_projection_revision();
DROP TRIGGER IF EXISTS holds_projection_revision ON ticket_holds;
CREATE TRIGGER holds_projection_revision BEFORE UPDATE ON ticket_holds FOR EACH ROW EXECUTE FUNCTION bump_projection_revision();

CREATE OR REPLACE FUNCTION record_inventory_outbox() RETURNS trigger AS $$
BEGIN
    INSERT INTO availability_outbox(entity_type,entity_id,revision,payload)
    VALUES ('inventory',NEW.ticket_type_id,NEW.projection_revision,
        jsonb_build_object('ticket_type_id',NEW.ticket_type_id,'event_id',NEW.event_id,'capacity',NEW.capacity))
    ON CONFLICT (entity_type,entity_id,revision) DO NOTHING;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE OR REPLACE FUNCTION record_hold_outbox() RETURNS trigger AS $$
BEGIN
    INSERT INTO availability_outbox(entity_type,entity_id,revision,payload)
    VALUES ('hold',NEW.hold_id,NEW.projection_revision,
        jsonb_build_object('hold_id',NEW.hold_id,'ticket_type_id',NEW.ticket_type_id,'quantity',NEW.quantity,'status',NEW.status,'expires_at',NEW.expires_at))
    ON CONFLICT (entity_type,entity_id,revision) DO NOTHING;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS inventory_outbox_trigger ON ticket_inventory;
CREATE TRIGGER inventory_outbox_trigger AFTER INSERT OR UPDATE ON ticket_inventory FOR EACH ROW EXECUTE FUNCTION record_inventory_outbox();
DROP TRIGGER IF EXISTS hold_outbox_trigger ON ticket_holds;
CREATE TRIGGER hold_outbox_trigger AFTER INSERT OR UPDATE ON ticket_holds FOR EACH ROW EXECUTE FUNCTION record_hold_outbox();
INSERT INTO availability_outbox(entity_type,entity_id,revision,payload)
SELECT 'inventory',ticket_type_id,projection_revision,jsonb_build_object('ticket_type_id',ticket_type_id,'event_id',event_id,'capacity',capacity)
FROM ticket_inventory ON CONFLICT (entity_type,entity_id,revision) DO NOTHING;
INSERT INTO availability_outbox(entity_type,entity_id,revision,payload)
SELECT 'hold',hold_id,projection_revision,jsonb_build_object('hold_id',hold_id,'ticket_type_id',ticket_type_id,'quantity',quantity,'status',status,'expires_at',expires_at)
FROM ticket_holds ON CONFLICT (entity_type,entity_id,revision) DO NOTHING;

CREATE OR REPLACE FUNCTION record_inventory_deletion() RETURNS trigger AS $$
BEGIN
    INSERT INTO availability_outbox(entity_type,entity_id,revision,payload)
    VALUES ('inventory',OLD.ticket_type_id,OLD.projection_revision+1,
        jsonb_build_object('ticket_type_id',OLD.ticket_type_id,'event_id',OLD.event_id,'deleted',true))
    ON CONFLICT (entity_type,entity_id,revision) DO NOTHING;
    RETURN OLD;
END;
$$ LANGUAGE plpgsql;
CREATE OR REPLACE FUNCTION record_hold_deletion() RETURNS trigger AS $$
BEGIN
    INSERT INTO availability_outbox(entity_type,entity_id,revision,payload)
    VALUES ('hold',OLD.hold_id,OLD.projection_revision+1,
        jsonb_build_object('hold_id',OLD.hold_id,'ticket_type_id',OLD.ticket_type_id,'deleted',true))
    ON CONFLICT (entity_type,entity_id,revision) DO NOTHING;
    RETURN OLD;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS inventory_delete_outbox_trigger ON ticket_inventory;
CREATE TRIGGER inventory_delete_outbox_trigger AFTER DELETE ON ticket_inventory FOR EACH ROW EXECUTE FUNCTION record_inventory_deletion();
DROP TRIGGER IF EXISTS hold_delete_outbox_trigger ON ticket_holds;
CREATE TRIGGER hold_delete_outbox_trigger AFTER DELETE ON ticket_holds FOR EACH ROW EXECUTE FUNCTION record_hold_deletion();
