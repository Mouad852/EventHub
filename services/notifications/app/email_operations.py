"""Administrator-only review of uncertain email submissions."""
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from app.repository import NotificationRepository
from app.email_locks import USER_LOCK_NAMESPACE, user_lock_key
from app.domain.email_review import (
    DeliveryConflict, validate_review_request, validate_review_state,
    validate_suppression_clear, validate_suppression_version,
)


class DeliveryNotFound(Exception):
    pass


class SuppressionNotFound(Exception):
    pass


class EmailOperations:
    def __init__(self, url):
        self.url = url

    def list_review(self, limit, offset):
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            return conn.execute("""SELECT d.message_id,m.order_id,m.kind,d.provider,d.status,d.attempts,d.updated_at
                FROM notification_email_delivery d JOIN notification_messages m USING(message_id)
                WHERE d.status='REVIEW' OR (d.status='SENDING' AND d.updated_at < clock_timestamp()-interval '2 minutes')
                ORDER BY d.updated_at,d.message_id LIMIT %s OFFSET %s""", (limit, offset)).fetchall()

    def resolve(self, message_id, administrator_id, action, reason, expected_updated_at,
                confirmed_not_accepted=False, provider_message_id=None):
        status = validate_review_request(action, reason, confirmed_not_accepted, provider_message_id)
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            conn.execute("SET LOCAL lock_timeout = '2s'")
            row = conn.execute("SELECT order_id FROM notification_messages WHERE message_id=%s", (message_id,)).fetchone()
            if not row:
                raise DeliveryNotFound()
            NotificationRepository.lock(conn, row["order_id"])
            delivery = conn.execute("""SELECT status,updated_at,
                updated_at < clock_timestamp()-interval '2 minutes' AS stale
                FROM notification_email_delivery WHERE message_id=%s FOR UPDATE""", (message_id,)).fetchone()
            if not delivery:
                raise DeliveryNotFound()
            validate_review_state(
                delivery["status"], delivery["updated_at"], expected_updated_at, delivery["stale"]
            )
            conn.execute("""INSERT INTO notification_email_review_audit(audit_id,message_id,administrator_id,previous_status,action,reason)
                VALUES (%s,%s,%s,%s,%s,%s)""", (uuid4(), message_id, administrator_id, delivery["status"], action, reason.strip()))
            conn.execute("""UPDATE notification_email_delivery SET status=%s,provider_message_id=%s,
                lease_token=NULL,lease_until=NULL,next_attempt_at=clock_timestamp(),updated_at=clock_timestamp()
                WHERE message_id=%s""", (status, provider_message_id, message_id))
            return {"message_id": str(message_id), "status": status}

    def history(self, message_id, limit, offset):
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            if not conn.execute("SELECT 1 FROM notification_email_delivery WHERE message_id=%s", (message_id,)).fetchone():
                raise DeliveryNotFound()
            return conn.execute("""SELECT audit_id,administrator_id,previous_status,action,reason,created_at
                FROM notification_email_review_audit WHERE message_id=%s
                ORDER BY created_at DESC,audit_id DESC LIMIT %s OFFSET %s""", (message_id, limit, offset)).fetchall()

    def feedback(self, message_id, limit, offset):
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            if not conn.execute("SELECT 1 FROM notification_email_delivery WHERE message_id=%s", (message_id,)).fetchone():
                raise DeliveryNotFound()
            return conn.execute("""SELECT event_type,bounce_type,received_at FROM notification_email_feedback
                WHERE message_id=%s ORDER BY received_at DESC,sns_event_id DESC LIMIT %s OFFSET %s""",
                (message_id, limit, offset)).fetchall()

    def list_suppressions(self, limit, offset):
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            return conn.execute("""SELECT user_id,reason,version,created_at,updated_at
                FROM notification_email_suppression ORDER BY updated_at,user_id LIMIT %s OFFSET %s""",
                (limit, offset)).fetchall()

    def clear_suppression(self, user_id, administrator_id, expected_version, reason, confirmed_safe):
        validate_suppression_clear(reason, confirmed_safe)
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            conn.execute("SET LOCAL lock_timeout = '2s'")
            conn.execute("SELECT pg_advisory_xact_lock(%s,%s)", (USER_LOCK_NAMESPACE, user_lock_key(user_id)))
            row = conn.execute("SELECT reason,version FROM notification_email_suppression WHERE user_id=%s FOR UPDATE", (user_id,)).fetchone()
            if not row:
                raise SuppressionNotFound()
            validate_suppression_version(row["version"], expected_version)
            conn.execute("""INSERT INTO notification_email_suppression_audit
                (audit_id,user_id,administrator_id,previous_reason,previous_version,reason)
                VALUES (%s,%s,%s,%s,%s,%s)""", (uuid4(), user_id, administrator_id, row["reason"], row["version"], reason.strip()))
            conn.execute("DELETE FROM notification_email_suppression WHERE user_id=%s", (user_id,))
            return {"user_id": str(user_id), "status": "cleared"}

    def suppression_history(self, user_id, limit, offset):
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            return conn.execute("""SELECT audit_id,administrator_id,previous_reason,previous_version,reason,created_at
                FROM notification_email_suppression_audit WHERE user_id=%s
                ORDER BY created_at DESC,audit_id DESC LIMIT %s OFFSET %s""", (user_id,limit,offset)).fetchall()
