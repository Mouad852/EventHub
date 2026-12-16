from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from app.application.event_store import ConcurrencyError
from app.domain.order import OrderEvent


class PostgresOrderEventStore:
    def __init__(self, database_url: str):
        self.database_url = database_url

    def load(self, order_id: UUID) -> list[OrderEvent]:
        with psycopg.connect(self.database_url) as connection:
            rows = connection.execute(
                """
                SELECT event_type, schema_version, payload
                FROM order_events
                WHERE order_id = %s
                ORDER BY sequence_number
                """,
                (order_id,),
            ).fetchall()
        return [OrderEvent(event_type, schema_version, payload)
                for event_type, schema_version, payload in rows]

    def append(
        self, order_id: UUID, expected_version: int, events: list[OrderEvent]
    ) -> None:
        if expected_version < 0:
            raise ValueError("Expected version cannot be negative")
        if not events:
            raise ValueError("At least one event is required")

        # A transaction-scoped lock serializes writers using this adapter.
        lock_key = int.from_bytes(order_id.bytes[:8], "big", signed=True)
        with psycopg.connect(self.database_url) as connection:
            connection.execute("SELECT pg_advisory_xact_lock(%s)", (lock_key,))
            current_version = connection.execute(
                "SELECT COALESCE(MAX(sequence_number), 0) FROM order_events WHERE order_id = %s",
                (order_id,),
            ).fetchone()[0]
            if current_version != expected_version:
                raise ConcurrencyError(
                    f"Expected version {expected_version}, but the current version is {current_version}"
                )
            for offset, event in enumerate(events, start=1):
                connection.execute(
                    """
                    INSERT INTO order_events
                        (event_id, order_id, sequence_number, event_type, schema_version, payload)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (uuid4(), order_id, expected_version + offset, event.event_type,
                     event.schema_version, Jsonb(event.data)),
                )
