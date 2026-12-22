CREATE TABLE IF NOT EXISTS ticket_outbox (
    event_id UUID PRIMARY KEY,
    ticket_id UUID NOT NULL,
    revision INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    payload JSONB NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    published_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ticket_outbox_pending_idx ON ticket_outbox(occurred_at,event_id) WHERE published_at IS NULL;

CREATE OR REPLACE FUNCTION record_ticket_outbox() RETURNS trigger AS $$
BEGIN
    INSERT INTO ticket_outbox(event_id,ticket_id,revision,event_type,schema_version,payload,occurred_at)
    VALUES (NEW.event_id,NEW.ticket_id,NEW.sequence_number,NEW.event_type,NEW.schema_version,
        CASE WHEN NEW.event_type='TicketIssued' THEN jsonb_build_object('order_id',NEW.payload->>'order_id') ELSE '{}'::jsonb END,
        NEW.occurred_at)
    ON CONFLICT (event_id) DO NOTHING;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS ticket_outbox_trigger ON ticket_events;
CREATE TRIGGER ticket_outbox_trigger AFTER INSERT ON ticket_events FOR EACH ROW EXECUTE FUNCTION record_ticket_outbox();

INSERT INTO ticket_outbox(event_id,ticket_id,revision,event_type,schema_version,payload,occurred_at)
SELECT event_id,ticket_id,sequence_number,event_type,schema_version,
    CASE WHEN event_type='TicketIssued' THEN jsonb_build_object('order_id',payload->>'order_id') ELSE '{}'::jsonb END,
    occurred_at FROM ticket_events ON CONFLICT (event_id) DO NOTHING;

CREATE OR REPLACE FUNCTION record_ticket_redaction() RETURNS trigger AS $$
BEGIN
    IF OLD.sequence_number = 1 THEN
        DELETE FROM ticket_outbox WHERE ticket_id=OLD.ticket_id;
        INSERT INTO ticket_outbox(event_id,ticket_id,revision,event_type,schema_version,payload)
        VALUES (gen_random_uuid(),OLD.ticket_id,2147483647,'TicketRedacted',1,'{}'::jsonb);
    END IF;
    RETURN OLD;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS ticket_redaction_trigger ON ticket_events;
CREATE TRIGGER ticket_redaction_trigger AFTER DELETE ON ticket_events FOR EACH ROW EXECUTE FUNCTION record_ticket_redaction();
