import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.adapters.postgres_orders import PostgresOrderRepository
from app.application.orders import IdempotencyConflict
from app.main import app, get_repository
from app.security import Principal, current_user

DATABASE_URL = os.getenv("ORDERS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5432/eventhub_orders_test")


@pytest.fixture
def context():
    attendee_id = uuid4()
    repository = PostgresOrderRepository(DATABASE_URL)
    app.dependency_overrides[get_repository] = lambda: repository
    app.dependency_overrides[current_user] = lambda: Principal(attendee_id, "attendee")
    with TestClient(app) as client:
        yield client, attendee_id, repository
    app.dependency_overrides.pop(get_repository, None)
    app.dependency_overrides.pop(current_user, None)
    with psycopg.connect(DATABASE_URL) as connection:
        rows = connection.execute("SELECT order_id FROM order_requests WHERE attendee_id = %s", (attendee_id,)).fetchall()
        for (order_id,) in rows:
            connection.execute("DELETE FROM booking_sagas WHERE order_id = %s", (order_id,))
            connection.execute("DELETE FROM order_events WHERE order_id = %s", (order_id,))
        connection.execute("DELETE FROM order_requests WHERE attendee_id = %s", (attendee_id,))


def test_create_retrieve_retry_and_conflict(context):
    client, attendee, _ = context
    body = {"event_id": str(uuid4()), "ticket_type_id": str(uuid4()), "quantity": 2}
    headers = {"Idempotency-Key": "booking-1"}
    created = client.post("/orders", json=body, headers=headers)
    assert created.status_code == 201
    assert created.json()["attendee_id"] == str(attendee)
    assert client.post("/orders", json={**body,"attendee_id":str(uuid4())}, headers=headers).status_code == 422
    assert created.json()["status"] == "PENDING"
    location = created.headers["location"]
    assert client.get(location).json() == created.json()
    retry = client.post("/orders", json=body, headers=headers)
    assert retry.status_code == 200
    assert retry.json() == created.json()
    assert client.post("/orders", json={**body, "quantity": 3}, headers=headers).status_code == 409
    assert client.post("/orders", json=body).status_code == 422
    assert client.post("/orders", json={**body, "quantity": 0}, headers=headers).status_code == 422
    assert client.get(f"/orders/{uuid4()}").status_code == 404


def test_parallel_same_key_creates_only_one_order(context):
    _, attendee, repository = context
    event_id, ticket_type_id = uuid4(), uuid4()
    barrier = Barrier(2)

    def create(_):
        barrier.wait(timeout=5)
        return repository.create_once(attendee, event_id, ticket_type_id, 1, "same-key")

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(create, range(2)))
    assert results[0][0].order_id == results[1][0].order_id
    assert sorted(created for _, created in results) == [False, True]
    with pytest.raises(IdempotencyConflict):
        repository.create_once(attendee, event_id, ticket_type_id, 2, "same-key")


def test_pending_order_cannot_be_cancelled_through_confirmed_order_policy(context):
    client, attendee, _ = context
    body = {"event_id": str(uuid4()), "ticket_type_id": str(uuid4()), "quantity": 1}
    created = client.post("/orders", json=body, headers={"Idempotency-Key": "pending-cancellation"})
    assert created.status_code == 201
    assert client.post(f"/orders/{created.json()['order_id']}/cancel").status_code == 409
    assert client.post(f"/orders/{uuid4()}/cancel").status_code == 404


def test_order_access_is_limited_to_owner_or_admin(context):
    client, attendee, repo = context
    order, _ = repo.create_once(attendee, uuid4(), uuid4(), 1, str(uuid4()))
    app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "attendee")
    assert client.get(f"/orders/{order.order_id}").status_code == 403
    assert client.post(f"/orders/{order.order_id}/cancel").status_code == 403
    app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "organizer")
    assert client.post("/orders", json={"event_id":str(uuid4()),"ticket_type_id":str(uuid4()),"quantity":1}, headers={"Idempotency-Key":"not-attendee"}).status_code == 403
    app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "administrator")
    assert client.get(f"/orders/{order.order_id}").status_code == 200
