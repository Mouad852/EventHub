"""Administrative inspection and safe rescheduling of failed saga steps."""
from uuid import uuid4
import psycopg
from psycopg.rows import dict_row


class SagaNotFound(Exception):
    pass


class SagaNotRetryable(Exception):
    pass


class SagaOperations:
    def __init__(self, database_url):
        self.database_url = database_url

    def list_retrying(self, min_attempts, limit, offset):
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            return conn.execute("""SELECT order_id,stage,attempts,last_error,next_attempt_at,updated_at
                FROM booking_sagas WHERE stage NOT IN ('COMPLETED','CANCELLED') AND last_error IS NOT NULL
                AND attempts >= %s ORDER BY attempts DESC,updated_at,order_id LIMIT %s OFFSET %s""",
                (min_attempts,limit,offset)).fetchall()

    def request_retry(self, order_id, administrator_id):
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            conn.execute("SET LOCAL lock_timeout = '2s'")
            saga = conn.execute("SELECT stage,attempts,last_error FROM booking_sagas WHERE order_id=%s FOR UPDATE", (order_id,)).fetchone()
            if not saga:
                raise SagaNotFound("Booking saga not found")
            if saga["stage"] in {"COMPLETED", "CANCELLED"} or not saga["last_error"]:
                raise SagaNotRetryable("Only a failed, non-terminal saga can be retried")
            conn.execute("""INSERT INTO saga_retry_audit(audit_id,order_id,administrator_id,stage,attempts)
                VALUES (%s,%s,%s,%s,%s)""", (uuid4(),order_id,administrator_id,saga["stage"],saga["attempts"]))
            conn.execute("UPDATE booking_sagas SET next_attempt_at=clock_timestamp() WHERE order_id=%s", (order_id,))
            return {"order_id":str(order_id),"stage":saga["stage"],"attempts":saga["attempts"],"status":"retry_scheduled"}

    def retry_history(self, order_id, limit, offset):
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            return conn.execute("""SELECT audit_id,order_id,administrator_id,stage,attempts,requested_at
                FROM saga_retry_audit WHERE order_id=%s ORDER BY requested_at DESC,audit_id DESC LIMIT %s OFFSET %s""",
                (order_id,limit,offset)).fetchall()
