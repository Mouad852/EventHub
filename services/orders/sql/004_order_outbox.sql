CREATE TABLE IF NOT EXISTS order_outbox (
    event_id UUID PRIMARY KEY,
    order_id UUID NOT NULL,
    revision INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    payload JSONB NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    published_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS order_outbox_pending_idx ON order_outbox(occurred_at,event_id) WHERE published_at IS NULL;

CREATE OR REPLACE FUNCTION record_order_outbox() RETURNS trigger AS $$
BEGIN
    INSERT INTO order_outbox(event_id,order_id,revision,event_type,schema_version,payload,occurred_at)
    VALUES (NEW.event_id,NEW.order_id,NEW.sequence_number,NEW.event_type,NEW.schema_version,
            CASE WHEN NEW.event_type='OrderCreated' THEN NEW.payload - 'attendee_id' ELSE NEW.payload END,NEW.occurred_at)
    ON CONFLICT (event_id) DO NOTHING;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS order_outbox_trigger ON order_events;
CREATE TRIGGER order_outbox_trigger AFTER INSERT ON order_events FOR EACH ROW EXECUTE FUNCTION record_order_outbox();
INSERT INTO order_outbox(event_id,order_id,revision,event_type,schema_version,payload,occurred_at)
SELECT event_id,order_id,sequence_number,event_type,schema_version,
       CASE WHEN event_type='OrderCreated' THEN payload - 'attendee_id' ELSE payload END,occurred_at
FROM order_events ON CONFLICT (event_id) DO NOTHING;

CREATE OR REPLACE FUNCTION record_order_redaction() RETURNS trigger AS $$
BEGIN
    IF OLD.sequence_number = 1 THEN
        INSERT INTO order_outbox(event_id,order_id,revision,event_type,schema_version,payload,occurred_at)
        VALUES (gen_random_uuid(),OLD.order_id,2147483647,'OrderRedacted',1,'{}'::jsonb,clock_timestamp());
    END IF;
    RETURN OLD;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS order_redaction_trigger ON order_events;
CREATE TRIGGER order_redaction_trigger AFTER DELETE ON order_events FOR EACH ROW EXECUTE FUNCTION record_order_redaction();
