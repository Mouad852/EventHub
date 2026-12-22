"""PostgreSQL transaction and locking adapter for booking-saga execution."""
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.application.saga_runner import PersistenceFailure
from app.domain.order import OrderEvent


class PostgresSagaSession:
    def __init__(self, connection):
        self.connection = connection

    def claim(self):
        try:
            return self.connection.execute(
                """SELECT * FROM booking_sagas WHERE stage NOT IN ('COMPLETED','CANCELLED')
                   AND next_attempt_at <= clock_timestamp() ORDER BY next_attempt_at
                   FOR UPDATE SKIP LOCKED LIMIT 1"""
            ).fetchone()
        except psycopg.Error as exc:
            raise PersistenceFailure("Could not claim saga") from exc

    def load_events(self, order_id):
        try:
            rows = self.connection.execute(
                "SELECT event_type,schema_version,payload FROM order_events WHERE order_id=%s ORDER BY sequence_number",
                (order_id,),
            ).fetchall()
        except psycopg.Error as exc:
            raise PersistenceFailure("Could not read order events") from exc
        return [OrderEvent(row["event_type"], row["schema_version"], row["payload"]) for row in rows]

    def retry(self, saga, reason):
        attempts = saga["attempts"] + 1
        delay = min(60, 2 ** min(attempts, 6))
        try:
            self.connection.execute("""UPDATE booking_sagas SET attempts=%s, last_error=%s,
                next_attempt_at=clock_timestamp() + make_interval(secs => %s), updated_at=clock_timestamp()
                WHERE order_id=%s""", (attempts, reason, delay, saga["order_id"]))
        except psycopg.Error as exc:
            raise PersistenceFailure("Could not record saga retry") from exc

    def transition(self, saga, context, sequence, stage, event_name, event_data, traceparent):
        try:
            if event_name:
                self.connection.execute("SELECT set_config('eventhub.traceparent', %s, true)", (traceparent or "",))
                self.connection.execute("""INSERT INTO order_events(event_id,order_id,sequence_number,event_type,schema_version,payload)
                    VALUES (%s,%s,%s,%s,1,%s)""", (uuid4(), saga["order_id"], sequence, event_name, Jsonb(event_data)))
            self.connection.execute("""UPDATE booking_sagas SET stage=%s, context=%s, attempts=0, last_error=NULL,
                next_attempt_at=clock_timestamp(), updated_at=clock_timestamp() WHERE order_id=%s""",
                (stage, Jsonb(context), saga["order_id"]))
        except psycopg.Error as exc:
            raise PersistenceFailure("Could not save saga transition") from exc


class PostgresSagaStore:
    def __init__(self, database_url):
        self.database_url = database_url

    @contextmanager
    def transaction(self):
        with psycopg.connect(self.database_url, row_factory=dict_row) as connection:
            yield PostgresSagaSession(connection)
