-- Persist the W3C parent so a worker can continue a trace after the API returns.
ALTER TABLE booking_sagas ADD COLUMN IF NOT EXISTS traceparent TEXT;
ALTER TABLE order_outbox ADD COLUMN IF NOT EXISTS traceparent TEXT;

CREATE OR REPLACE FUNCTION record_order_outbox() RETURNS trigger AS $$
BEGIN
    INSERT INTO order_outbox(event_id,order_id,revision,event_type,schema_version,payload,occurred_at,traceparent)
    VALUES (NEW.event_id,NEW.order_id,NEW.sequence_number,NEW.event_type,NEW.schema_version,
            CASE WHEN NEW.event_type='OrderCreated' THEN NEW.payload - 'attendee_id' ELSE NEW.payload END,
            NEW.occurred_at,NULLIF(current_setting('eventhub.traceparent', true), ''))
    ON CONFLICT (event_id) DO NOTHING;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
