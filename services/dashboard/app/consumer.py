"""Consume dashboard events with manual acknowledgements and a dead-letter queue."""
import json
import logging
import os
import time
import pika
import psycopg
from app.projection import DashboardProjection

LOG = logging.getLogger("dashboard-consumer")


def main():
    logging.basicConfig(level=logging.INFO)
    database, rabbit = os.getenv("DASHBOARD_DATABASE_URL"), os.getenv("RABBITMQ_URL")
    if not database or not rabbit:
        raise RuntimeError("DASHBOARD_DATABASE_URL and RABBITMQ_URL are required")
    projector = DashboardProjection(database)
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
            channel.basic_qos(prefetch_count=1)
            def consume(ch, method, properties, body):
                try:
                    projector.apply(json.loads(body))
                    ch.basic_ack(delivery_tag=method.delivery_tag)
                except (ValueError, TypeError, KeyError, psycopg.IntegrityError):
                    LOG.exception("Invalid projection event sent to dead-letter queue")
                    ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
                except Exception:
                    LOG.exception("Projection failed; delivery will be retried")
                    time.sleep(2)
                    ch.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
            channel.basic_consume(queue="dashboard.events", on_message_callback=consume, auto_ack=False)
            channel.start_consuming()
        except Exception:
            LOG.exception("Dashboard consumer disconnected; reconnecting")
            time.sleep(2)
        finally:
            if connection and connection.is_open:
                connection.close()


if __name__ == "__main__":
    main()
