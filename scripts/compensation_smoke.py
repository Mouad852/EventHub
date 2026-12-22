"""Exercise real service compensation with fault injection and disposable data."""
import os
import sys
from pathlib import Path
from uuid import uuid4
import psycopg
from smoke_auth import INTERNAL_KEY

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "orders"))
from app.adapters.postgres_orders import PostgresOrderRepository
from app.booking_worker import BookingWorker, HttpServices, RemoteError
from app.domain.order import OrderStatus

DB = lambda port, name: f"postgresql://eventhub:eventhub_local@127.0.0.1:{port}/eventhub_{name}"
orders_db, availability_db, payments_db, tickets_db = DB(5432,"orders_test"), DB(5433,"availability"), DB(5434,"payments"), DB(5435,"tickets")
os.environ["EVENTHUB_INTERNAL_KEY"] = INTERNAL_KEY
event_id, ticket_type, order_id = uuid4(), uuid4(), None

class FaultServices(HttpServices):
    refund_timeout = True
    def issue(self, context):
        # Simulate a prior successful issue whose outcome is followed by a conflict.
        super().issue(context)
        raise RemoteError("tickets", 409)
    def refund(self, order, context):
        result = super().refund(order, context)
        if self.refund_timeout:
            self.refund_timeout = False
            raise RemoteError("payment", None)
        return result

try:
    with psycopg.connect(availability_db) as conn:
        conn.execute("INSERT INTO events(event_id,organizer_id,title,venue,city,category,starts_at,status) VALUES (%s,%s,'Compensation test','Room','City','Workshop',clock_timestamp()+interval '1 day','PUBLISHED')", (event_id,uuid4()))
        conn.execute("INSERT INTO ticket_inventory(ticket_type_id,event_id,capacity,price_minor,currency) VALUES (%s,%s,1,250,'MAD')", (ticket_type,event_id))
    repo = PostgresOrderRepository(orders_db)
    order, _ = repo.create_once(uuid4(),event_id,ticket_type,1,str(uuid4()))
    order_id = order.order_id
    worker = BookingWorker(orders_db, FaultServices("http://127.0.0.1:8001","http://127.0.0.1:8002","http://127.0.0.1:8003"))
    for _ in range(5): assert worker.run_once()
    assert repo.get(order_id).status == OrderStatus.CANCELLING
    assert worker.run_once()  # Atomically block new issuance and cancel the issued ticket.
    assert worker.run_once()  # Refund succeeds, then the simulated response is lost.
    with psycopg.connect(availability_db) as conn:
        assert conn.execute("SELECT status FROM ticket_holds WHERE order_id=%s", (order_id,)).fetchone()[0] == "SOLD"
    with psycopg.connect(orders_db) as conn:
        assert conn.execute("SELECT stage FROM booking_sagas WHERE order_id=%s", (order_id,)).fetchone()[0] == "REFUND"
        conn.execute("UPDATE booking_sagas SET next_attempt_at=clock_timestamp() WHERE order_id=%s", (order_id,))
    worker = BookingWorker(orders_db, worker.services)  # Simulate a worker restart.
    assert worker.run_once()  # Finds the existing refund by idempotency key.
    assert worker.run_once()  # Availability verifies refund and releases capacity.
    assert repo.get(order_id).status == OrderStatus.CANCELLED
    with psycopg.connect(tickets_db) as conn:
        assert conn.execute("SELECT count(*) FROM ticket_issuance_blocks WHERE order_id=%s", (order_id,)).fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM ticket_events e JOIN ticket_index i ON i.ticket_id=e.ticket_id WHERE i.order_id=%s AND e.event_type='TicketCancelled'", (order_id,)).fetchone()[0] == 1
    with psycopg.connect(payments_db) as conn:
        assert conn.execute("SELECT count(*) FROM refunds r JOIN charges c ON c.charge_id=r.charge_id WHERE c.order_id=%s", (order_id,)).fetchone()[0] == 1
    with psycopg.connect(availability_db) as conn:
        assert conn.execute("SELECT status FROM ticket_holds WHERE order_id=%s", (order_id,)).fetchone()[0] == "RELEASED"
    print("PASS: existing ticket fenced and cancelled, uncertain refund recovered once, capacity released")
finally:
    if order_id:
        with psycopg.connect(orders_db) as conn:
            conn.execute("DELETE FROM booking_sagas WHERE order_id=%s", (order_id,)); conn.execute("DELETE FROM order_events WHERE order_id=%s", (order_id,)); conn.execute("DELETE FROM order_requests WHERE order_id=%s", (order_id,)); conn.execute("DELETE FROM order_outbox WHERE order_id=%s", (order_id,))
        with psycopg.connect(tickets_db) as conn:
            conn.execute("DELETE FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)", (order_id,)); conn.execute("DELETE FROM ticket_index WHERE order_id=%s", (order_id,)); conn.execute("DELETE FROM ticket_issuances WHERE order_id=%s", (order_id,)); conn.execute("DELETE FROM ticket_issuance_blocks WHERE order_id=%s", (order_id,))
        with psycopg.connect(payments_db) as conn:
            conn.execute("DELETE FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE order_id=%s)", (order_id,)); conn.execute("DELETE FROM charges WHERE order_id=%s", (order_id,))
    with psycopg.connect(availability_db) as conn:
        conn.execute("DELETE FROM ticket_holds WHERE ticket_type_id=%s", (ticket_type,)); conn.execute("DELETE FROM ticket_inventory WHERE ticket_type_id=%s", (ticket_type,)); conn.execute("DELETE FROM events WHERE event_id=%s", (event_id,))
