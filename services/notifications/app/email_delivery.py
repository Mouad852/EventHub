"""Durable email submission; uncertain provider outcomes require review."""
import logging
import os
import time
from datetime import datetime, timezone
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row

from app.adapters.http_client import request
from app.application.event_handler import Missing, Retry
from app.email_locks import USER_LOCK_NAMESPACE, user_lock_key
from app.domain.email_eligibility import decide_message, decide_reminder

LOG = logging.getLogger("notification_email")


def claim(url, provider="ses"):
    token = uuid4()
    with psycopg.connect(url, row_factory=dict_row) as conn:
        row = conn.execute("""SELECT d.message_id FROM notification_email_delivery d
            WHERE d.provider=%s AND ((d.status='PENDING' AND d.next_attempt_at <= clock_timestamp()) OR
                  (d.status='CLAIMED' AND d.lease_until < clock_timestamp()))
            ORDER BY d.next_attempt_at, d.message_id FOR UPDATE OF d SKIP LOCKED LIMIT 1""", (provider,)).fetchone()
        if row is None:
            return None
        conn.execute("""UPDATE notification_email_delivery SET status='CLAIMED', lease_token=%s,
            lease_until=clock_timestamp()+interval '60 seconds', updated_at=clock_timestamp()
            WHERE message_id=%s""", (token, row["message_id"]))
        return row["message_id"], token


def eligibility(message):
    """Recheck authoritative services immediately before submission; no data is logged."""
    try:
        order = request("ORDERS", f"/internal/orders/{message['order_id']}")
        user = request("IDENTITY", f"/internal/users/{message['user_id']}")
        decision = decide_message(message, order, user)
        if decision == "check_reminder":
            event = request("AVAILABILITY", f"/internal/events/{message['event_id']}")
            return decide_reminder(event, datetime.now(timezone.utc))
        return decision
    except Missing:
        return "cancel"
    except Retry:
        return "retry"
    except (AttributeError, KeyError, TypeError, ValueError):
        return "review"


class SesProvider:
    def __init__(self, client, sender, configuration_set):
        if not sender or not configuration_set:
            raise ValueError("SES sender and configuration set must be configured")
        self.client = client
        self.sender = sender
        self.configuration_set = configuration_set

    def send(self, message):
        response = self.client.send_email(
            FromEmailAddress=self.sender,
            ConfigurationSetName=self.configuration_set,
            Destination={"ToAddresses": [message["recipient_email"]]},
            Content={"Simple": {"Subject": {"Data": message["subject"], "Charset": "UTF-8"},
                                 "Body": {"Text": {"Data": message["body"], "Charset": "UTF-8"}}}},
            EmailTags=[{"Name": "eventhub_message_id", "Value": str(message["message_id"])}],
        )
        return response["MessageId"]


class SimulatedProvider:
    """Record a local receipt; never contact an email service."""
    def __init__(self, url):
        self.url = url

    def send(self, message):
        provider_id = f"simulated:{message['message_id']}"
        with psycopg.connect(self.url) as conn:
            row = conn.execute("""INSERT INTO notification_simulated_email(message_id,provider_message_id)
                VALUES (%s,%s) ON CONFLICT (message_id) DO UPDATE
                SET message_id=EXCLUDED.message_id RETURNING provider_message_id""",
                (message["message_id"], provider_id)).fetchone()
        return row[0]


def process_one(url, provider, check=eligibility, provider_name="ses"):
    item = claim(url, provider_name)
    if item is None:
        return False
    message_id, token = item
    with psycopg.connect(url, row_factory=dict_row, autocommit=True) as conn:
        row = conn.execute("SELECT order_id FROM notification_messages WHERE message_id=%s", (message_id,)).fetchone()
        if not row:
            return True
        key = int.from_bytes(UUID(str(row["order_id"])).bytes[:8], "big", signed=True)
        # Match the per-order lock used by cancellation and redaction, even during provider submission.
        conn.execute("SELECT pg_advisory_lock(%s)", (key,))
        user_key = None
        try:
            with conn.transaction():
                message = conn.execute("""SELECT m.*,d.status,d.lease_token FROM notification_messages m
                    JOIN notification_email_delivery d ON d.message_id=m.message_id
                    WHERE m.message_id=%s FOR UPDATE OF d""", (message_id,)).fetchone()
                if not message or message["status"] != "CLAIMED" or message["lease_token"] != token:
                    return True
                redacted = conn.execute("SELECT 1 FROM notification_redactions WHERE order_id=%s", (message["order_id"],)).fetchone()
                cancelled = conn.execute("SELECT 1 FROM notification_cancellations WHERE order_id=%s", (message["order_id"],)).fetchone()
                if redacted or (cancelled and message["kind"] != "cancellation"):
                    decision = "cancel"
                else:
                    decision = None
            user_key = user_lock_key(message["user_id"])
            conn.execute("SELECT pg_advisory_lock(%s,%s)", (USER_LOCK_NAMESPACE, user_key))
            if conn.execute("SELECT 1 FROM notification_email_suppression WHERE user_id=%s", (message["user_id"],)).fetchone():
                decision = "cancel"
            preference = conn.execute("SELECT email_enabled FROM notification_email_preferences WHERE user_id=%s", (message["user_id"],)).fetchone()
            if not preference or not preference["email_enabled"]:
                decision = "cancel"
            if decision is None:
                decision = check(message)
            if decision not in {"send", "cancel", "retry", "review"}:
                decision = "review"
            if decision != "send":
                status = {"cancel": "CANCELLED", "retry": "PENDING", "review": "REVIEW"}[decision]
                conn.execute("""UPDATE notification_email_delivery SET status=%s,lease_token=NULL,lease_until=NULL,
                    next_attempt_at=clock_timestamp()+interval '30 seconds',updated_at=clock_timestamp()
                    WHERE message_id=%s AND status='CLAIMED' AND lease_token=%s""", (status, message_id, token))
                return True
            with conn.transaction():
                changed = conn.execute("""UPDATE notification_email_delivery SET status='SENDING', attempts=attempts+1,
                    updated_at=clock_timestamp() WHERE message_id=%s AND status='CLAIMED' AND lease_token=%s""", (message_id, token))
                if changed.rowcount != 1:
                    return True
            try:
                provider_id = provider.send(message)
                if not isinstance(provider_id, str) or not provider_id:
                    raise ValueError("Missing provider message id")
            except Exception:
                # Any error after submission begins may hide an accepted email. Never retry automatically.
                conn.execute("""UPDATE notification_email_delivery SET status='REVIEW',lease_token=NULL,lease_until=NULL,
                    updated_at=clock_timestamp() WHERE message_id=%s AND status='SENDING' AND lease_token=%s""", (message_id, token))
                LOG.warning("Email submission requires review")
            else:
                conn.execute("""UPDATE notification_email_delivery SET status='ACCEPTED',provider_message_id=%s,
                    lease_token=NULL,lease_until=NULL,updated_at=clock_timestamp()
                    WHERE message_id=%s AND status='SENDING' AND lease_token=%s""", (provider_id, message_id, token))
            return True
        finally:
            if user_key is not None:
                conn.execute("SELECT pg_advisory_unlock(%s,%s)", (USER_LOCK_NAMESPACE, user_key))
            conn.execute("SELECT pg_advisory_unlock(%s)", (key,))


def main():
    mode = os.getenv("NOTIFICATION_EMAIL_MODE")
    if mode not in {"ses", "simulated"}:
        raise RuntimeError("Email delivery is disabled")
    if mode == "simulated":
        provider = SimulatedProvider(os.environ["NOTIFICATIONS_DATABASE_URL"])
    else:
        import boto3
        from botocore.config import Config
        sender = os.environ["SES_FROM_EMAIL"]
        client = boto3.client("sesv2", region_name=os.environ["AWS_REGION"],
                              config=Config(connect_timeout=2, read_timeout=4,
                                            retries={"total_max_attempts": 1}))
        provider = SesProvider(client, sender, os.environ["SES_CONFIGURATION_SET"])
    while True:
        try:
            if mode == "simulated" and os.getenv("NOTIFICATION_EMAIL_ENABLED", "false").lower() != "true":
                time.sleep(2)
                continue
            if not process_one(os.environ["NOTIFICATIONS_DATABASE_URL"], provider, provider_name=mode):
                time.sleep(2)
        except psycopg.Error:
            LOG.error("Email delivery database error")
            time.sleep(5)


if __name__ == "__main__":
    main()
