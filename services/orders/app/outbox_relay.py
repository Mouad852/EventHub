"""Relay committed outbox records to the durable dashboard queue."""
import json
import logging
import os
import time
import pika
import psycopg
from psycopg.rows import dict_row
from opentelemetry import trace
from opentelemetry.propagate import inject
from app.tracing import configure, parent_context

LOG = logging.getLogger("outbox-relay")
EXCHANGE = "eventhub.events"
QUEUE = "dashboard.events"


def publish_one(database_url: str, source: str, channel) -> bool:
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        if source == "orders":
            row = conn.execute("SELECT * FROM order_outbox WHERE published_at IS NULL ORDER BY occurred_at,event_id FOR UPDATE SKIP LOCKED LIMIT 1").fetchone()
            if not row:
                return False
            message = {"event_id":str(row["event_id"]),"source":"orders","entity_id":str(row["order_id"]),"revision":row["revision"],"event_type":row["event_type"],"schema_version":row["schema_version"],"payload":row["payload"]}
        elif source == "availability":
            row = conn.execute("SELECT * FROM availability_outbox WHERE published_at IS NULL ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1").fetchone()
            if not row:
                return False
            message = {"event_id":f"availability:{row['id']}","source":"availability","entity_id":str(row["entity_id"]),"revision":row["revision"],"event_type":row["entity_type"],"schema_version":1,"payload":row["payload"]}
        else:
            raise ValueError("Unknown outbox source")
        with trace.get_tracer(__name__).start_as_current_span("outbox.publish", context=parent_context(row.get("traceparent"))):
            headers = {}
            inject(headers)
            channel.basic_publish(exchange=EXCHANGE, routing_key=source, body=json.dumps(message).encode(),
                                  properties=pika.BasicProperties(delivery_mode=2, content_type="application/json", headers=headers), mandatory=True)
        if source == "orders":
            conn.execute("UPDATE order_outbox SET published_at=clock_timestamp() WHERE event_id=%s", (row["event_id"],))
        else:
            conn.execute("UPDATE availability_outbox SET published_at=clock_timestamp() WHERE id=%s", (row["id"],))
        return True


def main():
    logging.basicConfig(level=logging.INFO)
    configure("eventhub-orders-outbox")
    source, database, rabbit = (os.getenv(name) for name in ("OUTBOX_SOURCE","OUTBOX_DATABASE_URL","RABBITMQ_URL"))
    if source not in {"orders","availability"} or not database or not rabbit:
        raise RuntimeError("OUTBOX_SOURCE, OUTBOX_DATABASE_URL and RABBITMQ_URL are required")
    while True:
        connection = None
        try:
            connection = pika.BlockingConnection(pika.URLParameters(rabbit))
            channel = connection.channel()
            channel.exchange_declare(exchange=EXCHANGE, exchange_type="topic", durable=True)
            channel.exchange_declare(exchange="eventhub.dead", exchange_type="direct", durable=True)
            channel.queue_declare(queue="dashboard.dead", durable=True)
            channel.queue_bind(exchange="eventhub.dead", queue="dashboard.dead", routing_key="dashboard.dead")
            channel.queue_declare(queue=QUEUE, durable=True, arguments={"x-dead-letter-exchange":"eventhub.dead", "x-dead-letter-routing-key":"dashboard.dead"})
            channel.queue_bind(exchange=EXCHANGE, queue=QUEUE, routing_key="#")
            channel.queue_declare(queue="notification.dead", durable=True)
            channel.queue_bind(exchange="eventhub.dead", queue="notification.dead", routing_key="notification.dead")
            channel.queue_declare(queue="notification.events", durable=True, arguments={"x-dead-letter-exchange":"eventhub.dead", "x-dead-letter-routing-key":"notification.dead"})
            channel.queue_bind(exchange=EXCHANGE, queue="notification.events", routing_key="orders")
            channel.confirm_delivery()
            while True:
                if not publish_one(database, source, channel):
                    connection.process_data_events(time_limit=1)
        except Exception:
            LOG.exception("Outbox relay disconnected; pending records will be retried")
            time.sleep(2)
        finally:
            if connection and connection.is_open:
                connection.close()


if __name__ == "__main__":
    main()
