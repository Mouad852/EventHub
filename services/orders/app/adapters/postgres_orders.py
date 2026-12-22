import hashlib
import json
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from app.application.orders import IdempotencyConflict, OrderNotFound, InvalidOrderTransition
from app.domain.order import Order, OrderEvent, OrderStatus
from app.tracing import current_traceparent


class PostgresOrderRepository:
    def __init__(self, database_url: str):
        self.database_url = database_url

    def get(self, order_id: UUID) -> Order | None:
        with psycopg.connect(self.database_url) as connection:
            rows = connection.execute(
                "SELECT event_type, schema_version, payload FROM order_events "
                "WHERE order_id = %s ORDER BY sequence_number", (order_id,)
            ).fetchall()
        if not rows:
            return None
        return Order.replay([OrderEvent(*row) for row in rows])

    def list_for_attendee(self, attendee_id: UUID, limit: int, offset: int) -> list[Order]:
        with psycopg.connect(self.database_url) as connection:
            ids = [row[0] for row in connection.execute("""SELECT order_id FROM order_requests WHERE attendee_id=%s
                ORDER BY created_at DESC, order_id DESC LIMIT %s OFFSET %s""", (attendee_id,limit,offset)).fetchall()]
            if not ids:
                return []
            rows = connection.execute("SELECT order_id,event_type,schema_version,payload FROM order_events WHERE order_id=ANY(%s) ORDER BY order_id,sequence_number", (ids,)).fetchall()
            streams = {order_id: [] for order_id in ids}
            for order_id, kind, version, payload in rows:
                streams[order_id].append(OrderEvent(kind,version,payload))
            return [Order.replay(streams[order_id]) for order_id in ids]

    def request_cancellation(self, order_id: UUID) -> Order:
        with psycopg.connect(self.database_url) as connection:
            saga = connection.execute("SELECT stage FROM booking_sagas WHERE order_id=%s FOR UPDATE", (order_id,)).fetchone()
            if saga is None:
                raise OrderNotFound("Order not found")
            rows = connection.execute("SELECT event_type,schema_version,payload FROM order_events WHERE order_id=%s ORDER BY sequence_number", (order_id,)).fetchall()
            order = Order.replay([OrderEvent(*row) for row in rows])
            if order.status in {OrderStatus.CANCELLING, OrderStatus.CANCELLED}:
                return order
            if order.status != OrderStatus.CONFIRMED or saga[0] != "COMPLETED":
                raise InvalidOrderTransition("Only confirmed orders can be cancelled")
            event = OrderEvent("CancellationRequested", 1, {})
            connection.execute("INSERT INTO order_events(event_id,order_id,sequence_number,event_type,schema_version,payload) VALUES (%s,%s,%s,%s,1,%s)", (uuid4(),order_id,len(rows)+1,event.event_type,Jsonb(event.data)))
            connection.execute("UPDATE booking_sagas SET stage='CANCEL_TICKETS', attempts=0, last_error=NULL, next_attempt_at=clock_timestamp(), updated_at=clock_timestamp() WHERE order_id=%s", (order_id,))
            return Order.replay([OrderEvent(*row) for row in rows] + [event])

    def request_event_cancellation(self, event_id: UUID, order_id: UUID) -> Order:
        """Mark an order for organizer cancellation, including bookings still in flight."""
        with psycopg.connect(self.database_url) as connection:
            saga = connection.execute("SELECT stage,context FROM booking_sagas WHERE order_id=%s FOR UPDATE", (order_id,)).fetchone()
            if saga is None:
                raise OrderNotFound("Order not found")
            rows = connection.execute("SELECT event_type,schema_version,payload FROM order_events WHERE order_id=%s ORDER BY sequence_number", (order_id,)).fetchall()
            order = Order.replay([OrderEvent(*row) for row in rows])
            if order.event_id != event_id:
                raise InvalidOrderTransition("Order does not belong to event")
            if order.status == OrderStatus.CANCELLED:
                return order
            context = dict(saga[1])
            context["organizer_cancel"] = True
            stage = saga[0]
            if order.status == OrderStatus.CONFIRMED and stage == "COMPLETED":
                event = OrderEvent("CancellationRequested", 1, {"reason": "event_cancelled"})
                connection.execute("INSERT INTO order_events(event_id,order_id,sequence_number,event_type,schema_version,payload) VALUES (%s,%s,%s,%s,1,%s)", (uuid4(),order_id,len(rows)+1,event.event_type,Jsonb(event.data)))
                order = Order.replay([OrderEvent(*row) for row in rows] + [event])
                stage = "CANCEL_TICKETS"
            connection.execute("UPDATE booking_sagas SET stage=%s, context=%s, next_attempt_at=clock_timestamp(), updated_at=clock_timestamp() WHERE order_id=%s", (stage,Jsonb(context),order_id))
            return order

    def create_once(self, attendee_id: UUID, event_id: UUID, ticket_type_id: UUID,
                    quantity: int, idempotency_key: str) -> tuple[Order, bool]:
        fingerprint = hashlib.sha256(json.dumps(
            {"event_id": str(event_id), "ticket_type_id": str(ticket_type_id), "quantity": quantity},
            sort_keys=True, separators=(",", ":"),
        ).encode()).hexdigest()
        new_id = uuid4()
        created_event = Order.create(new_id, attendee_id, event_id, ticket_type_id, quantity)
        with psycopg.connect(self.database_url) as connection:
            row = connection.execute(
                """INSERT INTO order_requests
                   (attendee_id, idempotency_key, request_fingerprint, order_id)
                   VALUES (%s, %s, %s, %s)
                   ON CONFLICT (attendee_id, idempotency_key) DO NOTHING
                   RETURNING order_id""",
                (attendee_id, idempotency_key, fingerprint, new_id),
            ).fetchone()
            if row:
                parent = current_traceparent()
                connection.execute("SELECT set_config('eventhub.traceparent', %s, true)", (parent or "",))
                connection.execute(
                    """INSERT INTO order_events
                       (event_id, order_id, sequence_number, event_type, schema_version, payload)
                       VALUES (%s, %s, 1, %s, %s, %s)""",
                    (uuid4(), new_id, created_event.event_type,
                     created_event.schema_version, Jsonb(created_event.data)),
                )
                connection.execute(
                    "INSERT INTO booking_sagas(order_id, stage, traceparent) VALUES (%s, 'HOLD', %s)", (new_id,parent)
                )
                return Order.replay([created_event]), True
            existing = connection.execute(
                "SELECT request_fingerprint, order_id FROM order_requests "
                "WHERE attendee_id = %s AND idempotency_key = %s",
                (attendee_id, idempotency_key),
            ).fetchone()
            if existing[0] != fingerprint:
                raise IdempotencyConflict("Idempotency key used with different order details")
            rows = connection.execute(
                "SELECT event_type, schema_version, payload FROM order_events "
                "WHERE order_id = %s ORDER BY sequence_number", (existing[1],)
            ).fetchall()
            return Order.replay([OrderEvent(*event) for event in rows]), False
