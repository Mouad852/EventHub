import os
from uuid import uuid4
import psycopg
from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags
from app.adapters.postgres_orders import PostgresOrderRepository
from app.outbox_relay import publish_one

DB = os.getenv("ORDERS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5432/eventhub_orders_test")

def test_saga_and_outbox_keep_w3c_parent_and_publish_it():
    context = SpanContext(trace_id=int("1"*32,16), span_id=int("2"*16,16), is_remote=False, trace_flags=TraceFlags(1))
    order_id = None
    temporarily_published = []
    try:
        with trace.use_span(NonRecordingSpan(context), end_on_exit=False):
            order, _ = PostgresOrderRepository(DB).create_once(uuid4(),uuid4(),uuid4(),1,str(uuid4()))
        order_id = order.order_id
        with psycopg.connect(DB) as conn:
            parent = conn.execute("SELECT traceparent FROM booking_sagas WHERE order_id=%s", (order_id,)).fetchone()[0]
            outbox_parent = conn.execute("SELECT traceparent FROM order_outbox WHERE order_id=%s", (order_id,)).fetchone()[0]
            temporarily_published = [r[0] for r in conn.execute("UPDATE order_outbox SET published_at=clock_timestamp() WHERE order_id<>%s AND published_at IS NULL RETURNING event_id", (order_id,)).fetchall()]
        assert parent == outbox_parent == f"00-{'1'*32}-{'2'*16}-01"
        class Channel:
            properties = None
            def basic_publish(self, **kwargs):
                self.properties = kwargs["properties"]
        channel = Channel()
        assert publish_one(DB, "orders", channel)
        assert channel.properties.headers["traceparent"].split("-")[1] == "1"*32
    finally:
        if order_id:
            with psycopg.connect(DB) as conn:
                conn.execute("DELETE FROM booking_sagas WHERE order_id=%s", (order_id,))
                conn.execute("DELETE FROM order_events WHERE order_id=%s", (order_id,))
                conn.execute("DELETE FROM order_outbox WHERE order_id=%s", (order_id,))
                conn.execute("DELETE FROM order_requests WHERE order_id=%s", (order_id,))
                conn.execute("UPDATE order_outbox SET published_at=NULL WHERE event_id = ANY(%s)", (temporarily_published,))
