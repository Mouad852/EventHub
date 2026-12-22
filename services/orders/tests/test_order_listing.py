import os
from uuid import uuid4
import psycopg
from fastapi.testclient import TestClient
from app.adapters.postgres_orders import PostgresOrderRepository
from app.main import app, get_repository
from app.security import Principal, current_user

DB = os.getenv("ORDERS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5432/eventhub_orders_test")

def test_order_listing_is_scoped_to_attendee():
    repo, first, second = PostgresOrderRepository(DB), uuid4(), uuid4()
    a, _ = repo.create_once(first,uuid4(),uuid4(),1,str(uuid4()))
    b, _ = repo.create_once(second,uuid4(),uuid4(),1,str(uuid4()))
    app.dependency_overrides[get_repository] = lambda: repo
    app.dependency_overrides[current_user] = lambda: Principal(first,"attendee")
    try:
        client = TestClient(app)
        result = client.get("/orders")
        assert result.status_code == 200
        ids = {item["order_id"] for item in result.json()}
        assert str(a.order_id) in ids and str(b.order_id) not in ids
        assert client.get("/orders?limit=101").status_code == 422
        app.dependency_overrides[current_user] = lambda: Principal(second,"organizer")
        assert client.get("/orders").status_code == 403
    finally:
        app.dependency_overrides.clear()
        with psycopg.connect(DB) as conn:
            for item in (a,b):
                conn.execute("DELETE FROM booking_sagas WHERE order_id=%s", (item.order_id,))
                conn.execute("DELETE FROM order_events WHERE order_id=%s", (item.order_id,))
                conn.execute("DELETE FROM order_requests WHERE order_id=%s", (item.order_id,))
