import json
import logging
import os
import subprocess
import sys
import time
import pika

LOG = logging.getLogger("notifications")

def invoke(event):
    try:
        result = subprocess.run([sys.executable, "-m", "app.function"], input=json.dumps(event), text=True, capture_output=True, timeout=25)
        return result.returncode, result.stdout.strip()
    except subprocess.TimeoutExpired:
        return 75, ""

def main():
    logging.basicConfig(level=logging.INFO)
    while True:
        connection = None
        try:
            connection = pika.BlockingConnection(pika.URLParameters(os.environ["RABBITMQ_URL"]))
            channel = connection.channel()
            channel.exchange_declare(exchange="eventhub.events", exchange_type="topic", durable=True)
            channel.exchange_declare(exchange="eventhub.dead", exchange_type="direct", durable=True)
            channel.queue_declare(queue="notification.dead", durable=True)
            channel.queue_bind(exchange="eventhub.dead", queue="notification.dead", routing_key="notification.dead")
            channel.queue_declare(queue="notification.events", durable=True, arguments={"x-dead-letter-exchange":"eventhub.dead","x-dead-letter-routing-key":"notification.dead"})
            channel.queue_bind(exchange="eventhub.events", queue="notification.events", routing_key="orders")
            channel.basic_qos(prefetch_count=1)
            def consume(ch, method, properties, body):
                try:
                    event = json.loads(body)
                    if event.get("schema_version") != 1:
                        raise ValueError("Unsupported event schema")
                    headers = properties.headers or {}
                    if headers.get("traceparent"):
                        event["traceparent"] = headers["traceparent"]
                    code, _ = invoke(event)
                except (ValueError, TypeError):
                    code = 2
                if code == 0:
                    ch.basic_ack(method.delivery_tag)
                else:
                    ch.basic_nack(method.delivery_tag, requeue=code != 2)
                    if code != 2:
                        time.sleep(2)
            channel.basic_consume(queue="notification.events", on_message_callback=consume)
            channel.start_consuming()
        except Exception:
            LOG.exception("Notification consumer disconnected; retrying")
            time.sleep(2)
        finally:
            if connection and connection.is_open:
                connection.close()

if __name__ == "__main__":
    main()
