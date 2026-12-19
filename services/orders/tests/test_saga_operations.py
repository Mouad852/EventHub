import os
from uuid import uuid4
import psycopg
import pytest
from fastapi.testclient import TestClient
from app.adapters.postgres_orders import PostgresOrderRepository
from app.main import app, saga_operations
from app.observability import indicators, prometheus
from app.operations import SagaOperations
from app.security import Principal, current_user

DB = os.getenv("ORDERS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5432/eventhub_orders_test")

@pytest.fixture
def saga():
    repo = PostgresOrderRepository(DB)
    order, _ = repo.create_once(uuid4(),uuid4(),uuid4(),1,str(uuid4()))
    with psycopg.connect(DB) as conn:
        conn.execute("UPDATE booking_sagas SET stage='REFUND',attempts=5,last_error='payment request failed (unavailable)',next_attempt_at=clock_timestamp()+interval '1 hour' WHERE order_id=%s", (order.order_id,))
    yield order
    app.dependency_overrides.clear()
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM saga_retry_audit WHERE order_id=%s", (order.order_id,))
        conn.execute("DELETE FROM booking_sagas WHERE order_id=%s", (order.order_id,))
        conn.execute("DELETE FROM order_events WHERE order_id=%s", (order.order_id,))
        conn.execute("DELETE FROM order_requests WHERE order_id=%s", (order.order_id,))

def test_only_admin_can_inspect_and_retry_and_action_is_audited(saga):
    ops, admin_id = SagaOperations(DB), uuid4()
    app.dependency_overrides[saga_operations] = lambda: ops
    app.dependency_overrides[current_user] = lambda: Principal(uuid4(),"attendee")
    client = TestClient(app)
    assert client.get("/admin/sagas").status_code == 403
    assert client.post(f"/admin/sagas/{saga.order_id}/retry").status_code == 403
    assert client.get(f"/admin/sagas/{saga.order_id}/retry-history").status_code == 403
    app.dependency_overrides[current_user] = lambda: Principal(admin_id,"administrator")
    items = client.get("/admin/sagas?min_attempts=5").json()
    item = next(value for value in items if value["order_id"] == str(saga.order_id))
    assert item["stage"] == "REFUND" and item["attempts"] == 5
    assert "context" not in item and "attendee_id" not in item
    assert client.get("/admin/sagas?min_attempts=0").status_code == 422
    assert client.post(f"/admin/sagas/{saga.order_id}/retry").json()["status"] == "retry_scheduled"
    with psycopg.connect(DB) as conn:
        stage, attempts, error, due = conn.execute("SELECT stage,attempts,last_error,next_attempt_at <= clock_timestamp() FROM booking_sagas WHERE order_id=%s", (saga.order_id,)).fetchone()
        assert (stage,attempts,error,due) == ("REFUND",5,"payment request failed (unavailable)",True)
    history = client.get(f"/admin/sagas/{saga.order_id}/retry-history").json()
    assert len(history) == 1 and history[0]["administrator_id"] == str(admin_id)
    assert indicators(DB)["sagas_needing_review"] >= 1
    assert "eventhub_sagas_needing_review " in prometheus(indicators(DB))

def test_cannot_retry_terminal_healthy_or_missing_saga(saga):
    app.dependency_overrides[saga_operations] = lambda: SagaOperations(DB)
    app.dependency_overrides[current_user] = lambda: Principal(uuid4(),"administrator")
    client = TestClient(app)
    assert client.post(f"/admin/sagas/{uuid4()}/retry").status_code == 404
    with psycopg.connect(DB) as conn:
        conn.execute("UPDATE booking_sagas SET stage='COMPLETED' WHERE order_id=%s", (saga.order_id,))
    assert client.post(f"/admin/sagas/{saga.order_id}/retry").status_code == 409
    with psycopg.connect(DB) as conn:
        conn.execute("UPDATE booking_sagas SET stage='HOLD',last_error=NULL WHERE order_id=%s", (saga.order_id,))
    assert client.post(f"/admin/sagas/{saga.order_id}/retry").status_code == 409
    assert client.get(f"/admin/sagas/{saga.order_id}/retry-history").json() == []

def test_busy_saga_is_not_modified_or_audited(saga):
    app.dependency_overrides[saga_operations] = lambda: SagaOperations(DB)
    app.dependency_overrides[current_user] = lambda: Principal(uuid4(),"administrator")
    with psycopg.connect(DB) as conn:
        conn.execute("SELECT order_id FROM booking_sagas WHERE order_id=%s FOR UPDATE", (saga.order_id,))
        assert TestClient(app).post(f"/admin/sagas/{saga.order_id}/retry").status_code == 409
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT count(*) FROM saga_retry_audit WHERE order_id=%s", (saga.order_id,)).fetchone()[0] == 0
