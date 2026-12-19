import hashlib
import json
import os
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row


class NotificationRepository:
    def __init__(self, url):
        self.url = url

    @staticmethod
    def lock(conn, order_id):
        key = int.from_bytes(UUID(str(order_id)).bytes[:8], "big", signed=True)
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (key,))

    def send(self, message):
        data = message.model_dump(mode="json")
        fingerprint = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            self.lock(conn, message.order_id)
            if conn.execute("SELECT 1 FROM notification_redactions WHERE order_id=%s", (message.order_id,)).fetchone():
                return {"status": "redacted"}
            if message.kind != "cancellation" and conn.execute("SELECT 1 FROM notification_cancellations WHERE order_id=%s", (message.order_id,)).fetchone():
                return {"status": "cancelled"}
            existing = conn.execute("SELECT order_id,kind FROM notification_messages WHERE message_key=%s", (message.message_key,)).fetchone()
            if existing:
                if existing["order_id"] != message.order_id or existing["kind"] != message.kind:
                    raise ValueError("Message key already used for a different notification")
                return {"status": "duplicate"}
            message_id = uuid4()
            conn.execute("""INSERT INTO notification_messages(message_id,message_key,order_id,user_id,event_id,kind,recipient_email,subject,body,fingerprint)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (message_id,message.message_key,message.order_id,message.user_id,message.event_id,message.kind,message.recipient_email,message.subject,message.body,fingerprint))
            if os.getenv("NOTIFICATION_SNS_ENABLED", "false").lower() == "true":
                conn.execute("INSERT INTO notification_sns_outbox(message_id) VALUES (%s)", (message_id,))
            return {"status": "sent"}

    def schedule(self, reminder):
        with psycopg.connect(self.url) as conn:
            self.lock(conn, reminder.order_id)
            if conn.execute("SELECT 1 FROM notification_redactions WHERE order_id=%s UNION ALL SELECT 1 FROM notification_cancellations WHERE order_id=%s", (reminder.order_id, reminder.order_id)).fetchone():
                return {"status": "cancelled"}
            conn.execute("""INSERT INTO notification_reminders(order_id,user_id,event_id,due_at,event_starts_at,status)
                VALUES (%s,%s,%s,%s,%s,'PENDING') ON CONFLICT(order_id) DO UPDATE SET
                due_at=EXCLUDED.due_at,event_starts_at=EXCLUDED.event_starts_at,updated_at=clock_timestamp()
                WHERE notification_reminders.status='PENDING'""", (reminder.order_id,reminder.user_id,reminder.event_id,reminder.due_at,reminder.event_starts_at))
            return {"status": "scheduled"}

    def cancel(self, order_id):
        with psycopg.connect(self.url) as conn:
            self.lock(conn, order_id)
            if conn.execute("SELECT 1 FROM notification_redactions WHERE order_id=%s", (order_id,)).fetchone():
                return
            conn.execute("INSERT INTO notification_cancellations(order_id) VALUES (%s) ON CONFLICT DO NOTHING", (order_id,))
            conn.execute("UPDATE notification_reminders SET status='CANCELLED',updated_at=clock_timestamp() WHERE order_id=%s AND status='PENDING'", (order_id,))

    def redact(self, order_id):
        with psycopg.connect(self.url) as conn:
            self.lock(conn, order_id)
            conn.execute("INSERT INTO notification_redactions(order_id) VALUES (%s) ON CONFLICT DO NOTHING", (order_id,))
            for table in ("notification_messages", "notification_reminders", "notification_cancellations"):
                conn.execute(f"DELETE FROM {table} WHERE order_id=%s", (order_id,))

    def messages(self, user_id):
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            return conn.execute("SELECT message_id,order_id,event_id,kind,subject,body,sent_at FROM notification_messages WHERE user_id=%s ORDER BY sent_at DESC LIMIT 100", (user_id,)).fetchall()

    def claim(self):
        token = uuid4()
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            row = conn.execute("""SELECT order_id FROM notification_reminders WHERE status='PENDING' AND due_at <= clock_timestamp()
                AND next_attempt_at <= clock_timestamp() AND (lease_until IS NULL OR lease_until < clock_timestamp())
                ORDER BY due_at FOR UPDATE SKIP LOCKED LIMIT 1""").fetchone()
            if not row:
                return None
            conn.execute("UPDATE notification_reminders SET lease_token=%s,lease_until=clock_timestamp()+interval '60 seconds' WHERE order_id=%s", (token,row['order_id']))
            return row['order_id'], token

    def finish(self, order_id, token, outcome):
        with psycopg.connect(self.url) as conn:
            if outcome == "retry":
                conn.execute("UPDATE notification_reminders SET attempts=attempts+1,next_attempt_at=clock_timestamp()+interval '30 seconds',lease_token=NULL,lease_until=NULL WHERE order_id=%s AND lease_token=%s AND status='PENDING'", (order_id,token))
            elif outcome == "deferred":
                conn.execute("UPDATE notification_reminders SET lease_token=NULL,lease_until=NULL WHERE order_id=%s AND lease_token=%s AND status='PENDING'", (order_id,token))
            else:
                conn.execute("UPDATE notification_reminders SET status=%s,lease_token=NULL,lease_until=NULL,updated_at=clock_timestamp() WHERE order_id=%s AND lease_token=%s AND status='PENDING'", ("SENT" if outcome == "sent" else "CANCELLED",order_id,token))

    def claim_reconciliation(self):
        token = uuid4()
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            row = conn.execute("""SELECT order_id,event_id FROM notification_reminders
                WHERE status='PENDING' AND reconcile_after <= clock_timestamp()
                AND (reconcile_lease_until IS NULL OR reconcile_lease_until < clock_timestamp())
                ORDER BY reconcile_after,order_id FOR UPDATE SKIP LOCKED LIMIT 1""").fetchone()
            if not row:
                return None
            conn.execute("UPDATE notification_reminders SET reconcile_token=%s,reconcile_lease_until=clock_timestamp()+interval '30 seconds' WHERE order_id=%s", (token,row['order_id']))
            return row['order_id'], row['event_id'], token

    def finish_reconciliation(self, order_id, token, starts_at=None):
        with psycopg.connect(self.url) as conn:
            # The lease token prevents a slow, stale worker from overwriting a newer check.
            conn.execute("""UPDATE notification_reminders SET
                due_at=CASE WHEN %s::timestamptz IS NULL THEN due_at ELSE %s::timestamptz-interval '24 hours' END,
                event_starts_at=COALESCE(%s::timestamptz,event_starts_at),
                reconcile_after=clock_timestamp()+interval '30 seconds',reconcile_token=NULL,reconcile_lease_until=NULL,
                updated_at=clock_timestamp()
                WHERE order_id=%s AND reconcile_token=%s AND status='PENDING'""", (starts_at,starts_at,starts_at,order_id,token))
