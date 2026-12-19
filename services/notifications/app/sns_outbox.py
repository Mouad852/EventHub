"""Publish minimal notification signals to SNS with a durable, leased outbox."""
import json
import logging
import os
import time
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

LOG = logging.getLogger("notification_sns")


def claim(url, message_id=None):
    token = uuid4()
    with psycopg.connect(url, row_factory=dict_row) as conn:
        query = """SELECT message_id FROM notification_sns_outbox
            WHERE status='PENDING' AND next_attempt_at <= clock_timestamp()
            AND (lease_until IS NULL OR lease_until < clock_timestamp())
            AND (%s::uuid IS NULL OR message_id = %s::uuid)
            ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1"""
        row = conn.execute(query, (message_id, message_id)).fetchone()
        if row is None:
            return None
        conn.execute("""UPDATE notification_sns_outbox SET lease_token=%s,
            lease_until=clock_timestamp()+interval '60 seconds' WHERE message_id=%s""",
            (token, row["message_id"]))
        return row["message_id"], token


def finish(url, message_id, token, success):
    with psycopg.connect(url) as conn:
        if success:
            conn.execute("""UPDATE notification_sns_outbox SET status='PUBLISHED',
                published_at=clock_timestamp(), lease_token=NULL, lease_until=NULL
                WHERE message_id=%s AND lease_token=%s AND status='PENDING'""", (message_id, token))
        else:
            conn.execute("""UPDATE notification_sns_outbox SET attempts=attempts+1,
                next_attempt_at=clock_timestamp()+interval '30 seconds', lease_token=NULL, lease_until=NULL
                WHERE message_id=%s AND lease_token=%s AND status='PENDING'""", (message_id, token))


def publish_one(url, client, topic_arn, message_id=None):
    item = claim(url, message_id)
    if item is None:
        return False
    message_id, token = item
    try:
        # No email or body is placed on the broadcast topic. A secure consumer is still needed.
        payload = json.dumps({"schema_version": 1, "event_type": "NotificationAvailable",
                              "event_id": str(message_id)}, separators=(",", ":"))
        client.publish(TopicArn=topic_arn, Message=payload)
    except Exception:
        LOG.warning("SNS publish failed; notification will be retried")
        finish(url, message_id, token, False)
    else:
        finish(url, message_id, token, True)
    return True


def main():
    import boto3
    from botocore.config import Config
    url = os.environ["NOTIFICATIONS_DATABASE_URL"]
    topic = os.environ["NOTIFICATION_SNS_TOPIC_ARN"]
    client = boto3.client("sns", region_name=os.getenv("AWS_REGION") or None,
                          config=Config(connect_timeout=2, read_timeout=4,
                                        retries={"mode": "standard", "total_max_attempts": 2}))
    while True:
        try:
            if not publish_one(url, client, topic):
                time.sleep(2)
        except psycopg.Error:
            LOG.exception("SNS outbox database error")
            time.sleep(5)


if __name__ == "__main__":
    main()
