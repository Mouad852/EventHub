"""Publish sanitized ticket events after their database transaction commits."""
import json
import logging
import os
import time

import pika
import psycopg
from psycopg.rows import dict_row

LOG = logging.getLogger("tickets-outbox")


def publish_one(database_url, channel, event_id=None):
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        row = conn.execute("""SELECT * FROM ticket_outbox WHERE published_at IS NULL
            AND (%s::uuid IS NULL OR event_id=%s::uuid)
            ORDER BY occurred_at,event_id FOR UPDATE SKIP LOCKED LIMIT 1""", (event_id,event_id)).fetchone()
        if not row:
            return False
        message = {"event_id":f"tickets:{row['event_id']}", "source":"tickets",
                   "entity_id":str(row["ticket_id"]), "revision":row["revision"],
                   "event_type":row["event_type"], "schema_version":row["schema_version"], "payload":row["payload"]}
        channel.basic_publish(exchange="eventhub.events", routing_key="tickets", body=json.dumps(message).encode(),
                              properties=pika.BasicProperties(delivery_mode=2, content_type="application/json"), mandatory=True)
        conn.execute("UPDATE ticket_outbox SET published_at=clock_timestamp() WHERE event_id=%s", (row["event_id"],))
        return True


def main():
    logging.basicConfig(level=logging.INFO)
    database, rabbit = os.environ["TICKETS_DATABASE_URL"], os.environ["RABBITMQ_URL"]
    while True:
        connection = None
        try:
            connection = pika.BlockingConnection(pika.URLParameters(rabbit))
            channel = connection.channel()
            channel.exchange_declare(exchange="eventhub.events", exchange_type="topic", durable=True)
            channel.exchange_declare(exchange="eventhub.dead", exchange_type="direct", durable=True)
            channel.queue_declare(queue="dashboard.dead", durable=True)
            channel.queue_bind(exchange="eventhub.dead", queue="dashboard.dead", routing_key="dashboard.dead")
            channel.queue_declare(queue="dashboard.events", durable=True, arguments={"x-dead-letter-exchange":"eventhub.dead", "x-dead-letter-routing-key":"dashboard.dead"})
            channel.queue_bind(exchange="eventhub.events", queue="dashboard.events", routing_key="#")
            channel.confirm_delivery()
            while True:
                if not publish_one(database, channel):
                    connection.process_data_events(time_limit=1)
        except Exception:
            LOG.exception("Ticket outbox relay disconnected; committed events will be retried")
            time.sleep(2)
        finally:
            if connection and connection.is_open:
                connection.close()


if __name__ == "__main__":
    main()
