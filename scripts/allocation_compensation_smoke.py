"""Inject a commit conflict before and after a real allocation commit."""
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

class FaultServices(HttpServices):
    def __init__(self, committed):
        super().__init__("http://127.0.0.1:8001", "http://127.0.0.1:8002", "http://127.0.0.1:8003")
        self.committed = committed
    def commit(self, context):
        if self.committed:
            super().commit(context)
        raise RemoteError("availability", 409)

def exercise(committed):
    event_id, ticket_type, order_id = uuid4(), uuid4(), None
    try:
        with psycopg.connect(availability_db) as conn:
            conn.execute("INSERT INTO events(event_id,organizer_id,title,venue,city,category,starts_at,status) VALUES (%s,%s,'Allocation test','Room','City','Workshop',clock_timestamp()+interval '1 day','PUBLISHED')", (event_id,uuid4()))
            conn.execute("INSERT INTO ticket_inventory(ticket_type_id,event_id,capacity,price_minor,currency) VALUES (%s,%s,1,250,'MAD')", (ticket_type,event_id))
        repo = PostgresOrderRepository(orders_db)
        order, _ = repo.create_once(uuid4(),event_id,ticket_type,1,str(uuid4()))
        order_id = order.order_id
        services = FaultServices(committed)
        worker = BookingWorker(orders_db, services)
        for _ in range(4): assert worker.run_once()
        assert repo.get(order_id).status == OrderStatus.CANCELLING
        with psycopg.connect(availability_db) as conn:
            status = conn.execute("SELECT status FROM ticket_holds WHERE order_id=%s", (order_id,)).fetchone()[0]
            assert status == ("SOLD" if committed else "PAYMENT_IN_PROGRESS")
        assert worker.run_once()  # Verify the charge and fence allocation.
        with psycopg.connect(orders_db) as conn:
            context = conn.execute("SELECT context FROM booking_sagas WHERE order_id=%s", (order_id,)).fetchone()[0]
        try:
            HttpServices.commit(services, context)
            raise AssertionError("A late allocation commit passed the compensation fence")
        except RemoteError as exc:
            assert exc.status == 409
        assert worker.run_once()  # Block any delayed ticket issuance.
        assert worker.run_once()  # Refund the verified payment.
        with psycopg.connect(availability_db) as conn:
            assert conn.execute("SELECT status FROM ticket_holds WHERE order_id=%s", (order_id,)).fetchone()[0] == status
        assert worker.run_once()  # Verify the refund and release capacity.
        assert repo.get(order_id).status == OrderStatus.CANCELLED
        with psycopg.connect(availability_db) as conn:
            assert conn.execute("SELECT status FROM ticket_holds WHERE order_id=%s", (order_id,)).fetchone()[0] == "RELEASED"
        with psycopg.connect(payments_db) as conn:
            assert conn.execute("SELECT count(*) FROM refunds r JOIN charges c ON c.charge_id=r.charge_id WHERE c.order_id=%s", (order_id,)).fetchone()[0] == 1
        with psycopg.connect(tickets_db) as conn:
            assert conn.execute("SELECT count(*) FROM ticket_issuance_blocks WHERE order_id=%s", (order_id,)).fetchone()[0] == 1
    finally:
        if order_id:
            with psycopg.connect(orders_db) as conn:
                conn.execute("DELETE FROM booking_sagas WHERE order_id=%s", (order_id,)); conn.execute("DELETE FROM order_events WHERE order_id=%s", (order_id,)); conn.execute("DELETE FROM order_requests WHERE order_id=%s", (order_id,)); conn.execute("DELETE FROM order_outbox WHERE order_id=%s", (order_id,))
            with psycopg.connect(tickets_db) as conn:
                conn.execute("DELETE FROM ticket_issuance_blocks WHERE order_id=%s", (order_id,))
            with psycopg.connect(payments_db) as conn:
                conn.execute("DELETE FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE order_id=%s)", (order_id,)); conn.execute("DELETE FROM charges WHERE order_id=%s", (order_id,))
        with psycopg.connect(availability_db) as conn:
            conn.execute("DELETE FROM ticket_holds WHERE ticket_type_id=%s", (ticket_type,)); conn.execute("DELETE FROM ticket_inventory WHERE ticket_type_id=%s", (ticket_type,)); conn.execute("DELETE FROM events WHERE event_id=%s", (event_id,))

exercise(False)
exercise(True)
print("PASS: allocation fenced before/after commit; late commits rejected; refunds and release verified")
