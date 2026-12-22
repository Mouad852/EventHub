import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import psycopg
import pytest
from fastapi.testclient import TestClient
from app.adapters.postgres_availability import PostgresAvailability
from app.adapters.postgres_events import PostgresEvents
from app.domain.availability import Conflict
from app.domain.events import EventConflict
from app.main import app, get_event_repository
from app.security import Principal, current_user

DB = os.getenv("AVAILABILITY_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5433/eventhub_availability_test")


@pytest.fixture
def event():
    repo = PostgresEvents(DB)
    name = f"Unique-{uuid4()}"
    item = repo.create(uuid4(), name, "Cloud workshops", "Room 3", "Rabat", "Conference", datetime.now(timezone.utc) + timedelta(days=20))
    yield repo, item
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM event_cancellation_jobs WHERE event_id=%s", (item.event_id,))
        conn.execute("DELETE FROM ticket_holds WHERE ticket_type_id IN (SELECT ticket_type_id FROM ticket_inventory WHERE event_id=%s)", (item.event_id,))
        conn.execute("DELETE FROM ticket_inventory WHERE event_id=%s", (item.event_id,))
        conn.execute("DELETE FROM events WHERE event_id=%s", (item.event_id,))


def test_publication_search_and_moderation(event):
    repo, item = event
    assert repo.search(item.title, None, None, None, None, 50, 0) == []
    with pytest.raises(EventConflict):
        repo.transition(item.event_id, "submit")
    repo.add_ticket_type(item.event_id, "General", 4, 500, "MAD")
    assert repo.transition(item.event_id, "submit").status == "PENDING"
    with pytest.raises(EventConflict):
        repo.transition(item.event_id, "submit")
    assert repo.transition(item.event_id, "approve").status == "PUBLISHED"
    found = repo.search(item.title, "RABAT", "conference", item.starts_at - timedelta(days=1), item.starts_at + timedelta(days=1), 50, 0)
    assert [x.event_id for x in found] == [item.event_id]
    assert repo.search(item.title, "Casablanca", None, None, None, 50, 0) == []
    assert repo.transition(item.event_id, "suspend").status == "SUSPENDED"
    assert repo.search(item.title, None, None, None, None, 50, 0) == []
    assert repo.transition(item.event_id, "remove").status == "REMOVED"


def test_management_event_lists_enforce_owner_and_admin(event):
    repo, item = event
    app.dependency_overrides[get_event_repository] = lambda: repo
    app.dependency_overrides[current_user] = lambda: Principal(item.organizer_id, "organizer")
    try:
        client = TestClient(app)
        assert str(item.event_id) in {entry["event_id"] for entry in client.get("/my/events").json()}
        assert client.get("/admin/events").status_code == 403
        app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "organizer")
        assert str(item.event_id) not in {entry["event_id"] for entry in client.get("/my/events").json()}
        app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "administrator")
        assert str(item.event_id) in {entry["event_id"] for entry in client.get("/admin/events?status=DRAFT").json()}
        assert client.get("/admin/events?status=INVALID").status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_only_published_event_accepts_holds_and_suspension_blocks_new_payment(event):
    repo, item = event
    availability = PostgresAvailability(DB)
    ticket = repo.add_ticket_type(item.event_id, "Standard", 2, 500, "MAD")
    with pytest.raises(Conflict):
        availability.create_hold(uuid4(), ticket["ticket_type_id"], 1, item.event_id)
    repo.transition(item.event_id, "submit")
    repo.transition(item.event_id, "approve")
    hold = availability.create_hold(uuid4(), ticket["ticket_type_id"], 1, item.event_id)
    repo.transition(item.event_id, "suspend")
    with pytest.raises(Conflict):
        availability.create_hold(uuid4(), ticket["ticket_type_id"], 1, item.event_id)
    with pytest.raises(Conflict):
        availability.begin_payment(hold.hold_id)


def test_price_snapshot_and_capacity_constraints(event):
    repo, item = event
    availability = PostgresAvailability(DB)
    ticket = repo.add_ticket_type(item.event_id, "Standard", 3, 500, "MAD")
    repo.transition(item.event_id, "submit")
    repo.transition(item.event_id, "approve")
    hold = availability.create_hold(uuid4(), ticket["ticket_type_id"], 2, item.event_id)
    with pytest.raises(EventConflict):
        repo.update_ticket_type(item.event_id, ticket["ticket_type_id"], "Standard", 1, 900, "MAD")
    repo.update_ticket_type(item.event_id, ticket["ticket_type_id"], "Standard", 3, 900, "MAD")
    assert availability.get_hold(hold.hold_id).unit_price_minor == 500
    assert availability.create_hold(uuid4(), ticket["ticket_type_id"], 1, item.event_id).unit_price_minor == 900


def test_event_http_validation_and_ticket_management(event):
    repo, item = event
    app.dependency_overrides[get_event_repository] = lambda: repo
    app.dependency_overrides[current_user] = lambda: Principal(item.organizer_id, "organizer")
    try:
        with TestClient(app) as client:
            body = {"name":"General", "capacity":2, "price_minor":500, "currency":"MAD"}
            assert client.post(f"/events/{item.event_id}/ticket-types", json={**body,"capacity":0}).status_code == 422
            created = client.post(f"/events/{item.event_id}/ticket-types", json=body)
            assert created.status_code == 201
            assert len(client.get(f"/events/{item.event_id}/ticket-types").json()) == 1
            assert client.post(f"/events/{item.event_id}/transitions/submit").json()["status"] == "PENDING"
            assert client.post(f"/events/{item.event_id}/transitions/approve").status_code == 403
            app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "administrator")
            assert client.post(f"/events/{item.event_id}/transitions/approve").json()["status"] == "PUBLISHED"
            assert client.get("/events", params={"keyword":item.title}).json()[0]["event_id"] == str(item.event_id)
    finally:
        app.dependency_overrides.clear()


def test_cancel_stops_sales_and_creates_durable_job(event):
    repo, item = event
    availability = PostgresAvailability(DB)
    ticket = repo.add_ticket_type(item.event_id, "General", 2, 500, "MAD")
    repo.transition(item.event_id, "submit")
    repo.transition(item.event_id, "approve")
    hold = availability.create_hold(uuid4(), ticket["ticket_type_id"], 1, item.event_id)
    assert repo.transition(item.event_id, "cancel").status == "CANCELLED"
    assert repo.transition(item.event_id, "cancel").status == "CANCELLED"
    with pytest.raises(Conflict):
        availability.create_hold(uuid4(), ticket["ticket_type_id"], 1, item.event_id)
    with pytest.raises(Conflict):
        availability.begin_payment(hold.hold_id)
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT status FROM event_cancellation_jobs WHERE event_id=%s", (item.event_id,)).fetchone()[0] == "PENDING"


def test_cancellation_worker_waits_for_orders_and_retries(event):
    from app.event_cancellation_worker import EventCancellationWorker
    repo, item = event
    availability = PostgresAvailability(DB)
    ticket = repo.add_ticket_type(item.event_id, "General", 2, 500, "MAD")
    repo.transition(item.event_id, "submit")
    repo.transition(item.event_id, "approve")
    hold = availability.create_hold(uuid4(), ticket["ticket_type_id"], 1, item.event_id)
    repo.transition(item.event_id, "cancel")
    class Orders:
        ready = False
        def request(self, event_id, order_id):
            assert event_id == item.event_id and order_id == hold.order_id
            return "CANCELLED" if self.ready else "PENDING"
    orders = Orders()
    worker = EventCancellationWorker(DB, orders)
    assert worker.run_once()
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT status FROM event_cancellation_jobs WHERE event_id=%s", (item.event_id,)).fetchone()[0] == "PENDING"
        conn.execute("UPDATE event_cancellation_jobs SET next_attempt_at=clock_timestamp() WHERE event_id=%s", (item.event_id,))
    orders.ready = True
    assert worker.run_once()
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT status FROM event_cancellation_jobs WHERE event_id=%s", (item.event_id,)).fetchone()[0] == "COMPLETED"


def test_event_ownership_and_admin_moderation_are_enforced(event):
    repo, item = event
    app.dependency_overrides[get_event_repository] = lambda: repo
    app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "organizer")
    try:
        with TestClient(app) as client:
            details = {"title":"Other", "description":"", "venue":"Room", "city":"Rabat", "category":"Workshop", "starts_at":datetime.now(timezone.utc).isoformat()}
            assert client.put(f"/events/{item.event_id}", json=details).status_code == 403
            assert client.post(f"/events/{item.event_id}/transitions/cancel").status_code == 403
            assert client.post(f"/events/{item.event_id}/transitions/approve").status_code == 403
            app.dependency_overrides[current_user] = lambda: Principal(item.organizer_id, "organizer")
            assert client.put(f"/events/{item.event_id}", json=details).status_code == 200
            app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "attendee")
            assert client.post("/events", json={**details,"organizer_id":str(item.organizer_id)}).status_code == 422
            assert client.post("/events", json=details).status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_internal_holds_reject_missing_key(monkeypatch):
    monkeypatch.setenv("EVENTHUB_INTERNAL_KEY", "test-secret")
    with TestClient(app) as client:
        body={"order_id":str(uuid4()),"ticket_type_id":str(uuid4()),"quantity":1}
        assert client.post("/holds", json=body).status_code == 403
