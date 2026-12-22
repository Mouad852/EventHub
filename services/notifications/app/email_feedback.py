"""Process SES feedback from a policy-restricted SNS -> SQS subscription."""
import json
import logging
import os
import re
import time
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.email_locks import USER_LOCK_NAMESPACE, user_lock_key
from app.repository import NotificationRepository

LOG = logging.getLogger("notification_email_feedback")
SUPPORTED = {"Delivery", "Bounce", "Complaint", "Reject"}


def parse(body, topic_arn, account_id, configuration_set):
    if not topic_arn or not re.fullmatch(r"[0-9]{12}", account_id or "") or not configuration_set:
        raise ValueError("Feedback configuration is incomplete")
    try:
        envelope = json.loads(body)
        if not isinstance(envelope, dict) or envelope.get("Type") != "Notification" or envelope.get("TopicArn") != topic_arn:
            raise ValueError("Unexpected feedback envelope")
        sns_id = UUID(envelope["MessageId"])
        if str(sns_id) != envelope["MessageId"]:
            raise ValueError("Invalid feedback event identifier")
        event = json.loads(envelope["Message"])
        mail = event["mail"]
        tags = mail["tags"]
        if mail["sendingAccountId"] != account_id or tags["ses:configuration-set"] != [configuration_set]:
            raise ValueError("Unexpected SES sender or configuration set")
        tag = tags["eventhub_message_id"]
        if not isinstance(tag, list) or len(tag) != 1:
            raise ValueError("Invalid notification tag")
        message_id = UUID(tag[0])
        if str(message_id) != tag[0]:
            raise ValueError("Invalid notification tag")
        provider_id = mail["messageId"]
        if not isinstance(provider_id, str) or not 1 <= len(provider_id) <= 200:
            raise ValueError("Invalid provider message identifier")
        kind = event["eventType"]
        if kind not in SUPPORTED:
            return None
        bounce_type = None
        if kind == "Bounce":
            bounce_type = event["bounce"]["bounceType"]
            if bounce_type not in {"Permanent", "Transient", "Undetermined"}:
                raise ValueError("Invalid bounce type")
        return sns_id, message_id, provider_id, kind, bounce_type
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid feedback event") from exc


def process(url, body, topic_arn, account_id, configuration_set):
    parsed = parse(body, topic_arn, account_id, configuration_set)
    if parsed is None:
        return "ignored"
    sns_id, message_id, provider_id, kind, bounce_type = parsed
    with psycopg.connect(url, row_factory=dict_row) as conn:
        message = conn.execute("SELECT order_id,user_id FROM notification_messages WHERE message_id=%s", (message_id,)).fetchone()
        if not message:
            return "unmatched"
        NotificationRepository.lock(conn, message["order_id"])
        conn.execute("SELECT pg_advisory_xact_lock(%s,%s)", (USER_LOCK_NAMESPACE, user_lock_key(message["user_id"])))
        delivery = conn.execute("SELECT status,attempts,provider_message_id,provider FROM notification_email_delivery WHERE message_id=%s FOR UPDATE", (message_id,)).fetchone()
        if not delivery or delivery["provider"] != "ses":
            return "unmatched"
        existing = conn.execute("SELECT message_id FROM notification_email_feedback WHERE sns_event_id=%s", (sns_id,)).fetchone()
        if existing:
            if existing["message_id"] != message_id:
                raise ValueError("Conflicting feedback event")
            return "duplicate"
        if delivery["attempts"] < 1 or (delivery["provider_message_id"] and delivery["provider_message_id"] != provider_id):
            raise ValueError("Feedback does not match a submitted message")
        conn.execute("""INSERT INTO notification_email_feedback(sns_event_id,message_id,provider_message_id,event_type,bounce_type)
            VALUES (%s,%s,%s,%s,%s)""", (sns_id, message_id, provider_id, kind, bounce_type))
        # A feedback event proves SES accepted an earlier submission. Stop any queued retry.
        status = delivery["status"]
        if status in {"PENDING", "CLAIMED"}:
            status = "REVIEW"
        elif status in {"SENDING", "REVIEW"}:
            status = "ACCEPTED"
        conn.execute("""UPDATE notification_email_delivery SET status=%s, provider_message_id=%s,
            lease_token=NULL,lease_until=NULL,updated_at=clock_timestamp() WHERE message_id=%s""",
            (status, provider_id, message_id))
        if kind == "Complaint" or (kind == "Bounce" and bounce_type == "Permanent"):
            reason = "complaint" if kind == "Complaint" else "permanent_bounce"
            conn.execute("""INSERT INTO notification_email_suppression(user_id,reason) VALUES (%s,%s)
                ON CONFLICT(user_id) DO UPDATE SET reason=EXCLUDED.reason,updated_at=clock_timestamp(),
                version=gen_random_uuid()""",
                (message["user_id"], reason))
        return "recorded"


def poll_one(sqs, queue_url, database_url, topic_arn, account_id, configuration_set):
    response = sqs.receive_message(QueueUrl=queue_url, MaxNumberOfMessages=1, WaitTimeSeconds=20, VisibilityTimeout=60)
    messages = response.get("Messages", [])
    if not messages:
        return False
    message = messages[0]
    # Invalid or failed messages remain in the queue for its configured redrive policy.
    result = process(database_url, message["Body"], topic_arn, account_id, configuration_set)
    if result == "unmatched":
        raise ValueError("Feedback could not be correlated")
    sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=message["ReceiptHandle"])
    return True


def main():
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError
    if os.getenv("NOTIFICATION_EMAIL_FEEDBACK_MODE") != "sqs":
        raise RuntimeError("Email feedback processing is disabled")
    database_url = os.environ["NOTIFICATIONS_DATABASE_URL"]
    queue = os.environ["SES_FEEDBACK_QUEUE_URL"]
    topic = os.environ["SES_FEEDBACK_TOPIC_ARN"]
    account = os.environ["SES_AWS_ACCOUNT_ID"]
    configuration_set = os.environ["SES_CONFIGURATION_SET"]
    sqs = boto3.client("sqs", region_name=os.environ["AWS_REGION"])
    while True:
        try:
            poll_one(sqs, queue, database_url, topic, account, configuration_set)
        except (ValueError, KeyError, psycopg.Error, BotoCoreError, ClientError, OSError):
            LOG.warning("Email feedback processing failed; queue redrive will handle the message")
            time.sleep(5)


if __name__ == "__main__":
    main()
