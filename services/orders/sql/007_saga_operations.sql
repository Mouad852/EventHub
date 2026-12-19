CREATE TABLE IF NOT EXISTS saga_retry_audit (
    audit_id UUID PRIMARY KEY,
    order_id UUID NOT NULL,
    administrator_id UUID NOT NULL,
    stage TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS saga_retry_audit_order_idx ON saga_retry_audit(order_id, requested_at DESC);
CREATE INDEX IF NOT EXISTS booking_sagas_review_idx ON booking_sagas(attempts DESC, updated_at)
    WHERE last_error IS NOT NULL AND stage NOT IN ('COMPLETED','CANCELLED');
