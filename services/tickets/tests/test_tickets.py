import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
import psycopg
import pytest
from fastapi.testclient import TestClient
from app.domain import Conflict, replay
from app.main import app, repository, verifier
from app.repository import PostgresTickets
from app.verification import InvalidReservation, VerificationUnavailable
from app.access import access_checker
from app.security import Principal, current_user, require_internal

DB = os.getenv("TICKETS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5435/eventhub_tickets_test")

@pytest.fixture
def context():
    repo, order, hold, charge = PostgresTickets(DB), uuid4(), uuid4(), uuid4()
    user_id = uuid4()
    class Access:
        def order_owner(self, _): return user_id
        def event_organizer(self, _): return user_id
    app.dependency_overrides[current_user] = lambda: Principal(user_id, "attendee")
    app.dependency_overrides[access_checker] = lambda: Access()
    app.dependency_overrides[require_internal] = lambda: None
    yield repo, order, hold, charge
    app.dependency_overrides.clear()
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)", (order,))
        conn.execute("DELETE FROM ticket_outbox WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)", (order,))
        conn.execute("DELETE FROM ticket_index WHERE order_id=%s", (order,))
        conn.execute("DELETE FROM ticket_issuances WHERE order_id=%s", (order,))
        conn.execute("DELETE FROM ticket_issuance_blocks WHERE order_id=%s", (order,))


def test_ticket_issuance_replays_and_is_idempotent(context):
    repo, order, hold, charge = context
    tickets = repo.issue(order, hold, charge, 2)
    assert len(tickets) == 2 and len({t.code for t in tickets}) == 2
    assert repo.issue(order, hold, charge, 2) == tickets
    assert repo.get(tickets[0].ticket_id) == tickets[0]
    with pytest.raises(Conflict):
        repo.issue(order, hold, charge, 1)


def test_concurrent_check_in_allows_only_one(context):
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    barrier = Barrier(2)
    def check(_):
        barrier.wait(timeout=5)
        try:
            return repo.check_in(ticket.code).status
        except Conflict:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(check, range(2))) == ["CHECKED_IN", "conflict"]
    assert repo.get(ticket.ticket_id).status == "CHECKED_IN"


def test_replay_rejects_unknown_schema_version():
    with pytest.raises(ValueError, match="Unsupported"):
        replay([("TicketIssued", 2, {})])


def test_issue_api_fails_closed_if_verification_fails(context):
    repo, order, hold, charge = context
    class Checker:
        def verify(self, _):
            raise VerificationUnavailable("provider down")
    app.dependency_overrides[repository] = lambda: repo
    app.dependency_overrides[verifier] = lambda: Checker()
    try:
        with TestClient(app) as client:
            assert client.post("/issues", json={"hold_id":str(hold)}).status_code == 503
        with psycopg.connect(DB) as conn:
            assert conn.execute("SELECT count(*) FROM ticket_issuances WHERE order_id=%s", (order,)).fetchone()[0] == 0
    finally:
        app.dependency_overrides.clear()


def test_simultaneous_issue_requests_return_same_tickets(context):
    repo, order, hold, charge = context
    barrier = Barrier(2)
    def issue(_):
        barrier.wait(timeout=5)
        return repo.issue(order, hold, charge, 2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(issue, range(2)))
    assert results[0] == results[1]
    assert len(results[0]) == 2


def test_block_is_idempotent_revokes_tickets_and_prevents_late_issue(context):
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    assert repo.block_issuance(order, hold, charge)[0].status == "CANCELLED"
    assert repo.block_issuance(order, hold, charge)[0].status == "CANCELLED"
    with pytest.raises(Conflict):
        repo.issue(order, hold, charge, 1)
    assert repo.get(ticket.ticket_id).status == "CANCELLED"
    with pytest.raises(Conflict):
        repo.block_issuance(order, hold, uuid4())


def test_block_refuses_to_refund_used_ticket(context):
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    repo.check_in(ticket.code)
    with pytest.raises(Conflict, match="manual review"):
        repo.block_issuance(order, hold, charge)
    with psycopg.connect(DB) as conn:
        assert not conn.execute("SELECT 1 FROM ticket_issuance_blocks WHERE order_id=%s", (order,)).fetchone()


def test_concurrent_issue_and_block_leave_no_usable_ticket(context):
    repo, order, hold, charge = context
    barrier = Barrier(2)
    def issue():
        barrier.wait(timeout=5)
        try:
            repo.issue(order, hold, charge, 2)
        except Conflict:
            pass
    def block():
        barrier.wait(timeout=5)
        repo.block_issuance(order, hold, charge)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(issue), pool.submit(block)
        first.result(); second.result()
    assert all(ticket.status == "CANCELLED" for ticket in repo.list_for_order(order))
    with pytest.raises(Conflict):
        repo.issue(order, hold, charge, 2)


def test_issue_api_rejects_unpaid_reservation(context):
    repo, order, hold, charge = context
    class Checker:
        def verify(self, _):
            raise InvalidReservation("not paid")
    app.dependency_overrides[repository] = lambda: repo
    app.dependency_overrides[verifier] = lambda: Checker()
    try:
        with TestClient(app) as client:
            assert client.post("/issues", json={"hold_id":str(hold)}).status_code == 409
        with psycopg.connect(DB) as conn:
            assert conn.execute("SELECT count(*) FROM ticket_issuances WHERE order_id=%s", (order,)).fetchone()[0] == 0
    finally:
        app.dependency_overrides.clear()


def test_ticket_download_contains_issued_code(context):
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    app.dependency_overrides[repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.get(f"/tickets/{ticket.ticket_id}/download")
            assert response.status_code == 200
            assert "attachment" in response.headers["content-disposition"]
            assert response.headers["cache-control"] == "no-store"
            assert ticket.code in response.text
            assert client.get(f"/tickets/{uuid4()}/download").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_ticket_storage_is_only_called_after_ownership_check(context, monkeypatch):
    import app.main as main
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    calls = []
    class Store:
        def store_and_read(self, ticket_id, content):
            calls.append(ticket_id)
            return content
    monkeypatch.setattr(main, "ticket_document_storage", lambda: Store())
    app.dependency_overrides[repository] = lambda: repo
    app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "attendee")
    try:
        with TestClient(app) as client:
            assert client.get(f"/tickets/{ticket.ticket_id}/download").status_code == 403
        assert calls == []
    finally:
        app.dependency_overrides.clear()


def test_ticket_download_reports_storage_failure_without_provider_details(context, monkeypatch):
    import app.main as main
    from app.storage import TicketStorageUnavailable
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    class BrokenStore:
        def store_and_read(self, ticket_id, content):
            raise TicketStorageUnavailable("sensitive provider detail")
    monkeypatch.setattr(main, "ticket_document_storage", lambda: BrokenStore())
    app.dependency_overrides[repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.get(f"/tickets/{ticket.ticket_id}/download")
            assert response.status_code == 503
            assert "sensitive" not in response.text
    finally:
        app.dependency_overrides.clear()


def test_list_tickets_for_order(context):
    repo, order, hold, charge = context
    issued = repo.issue(order, hold, charge, 2)
    app.dependency_overrides[repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.get(f"/orders/{order}/tickets")
            assert response.status_code == 200
            assert {t["ticket_id"] for t in response.json()} == {str(t.ticket_id) for t in issued}
    finally:
        app.dependency_overrides.clear()


def test_cancellation_invalidates_all_tickets_idempotently(context):
    repo, order, hold, charge = context
    issued = repo.issue(order, hold, charge, 2)
    assert all(t.status == "CANCELLED" for t in repo.cancel_order(order))
    assert all(t.status == "CANCELLED" for t in repo.cancel_order(order))
    for ticket in issued:
        with pytest.raises(Conflict):
            repo.check_in(ticket.code)


def test_cancellation_of_partly_used_order_is_rejected_atomically(context):
    repo, order, hold, charge = context
    tickets = repo.issue(order, hold, charge, 2)
    repo.check_in(tickets[0].code)
    with pytest.raises(Conflict):
        repo.cancel_order(order)
    assert repo.get(tickets[1].ticket_id).status == "ISSUED"


def test_checkin_and_cancellation_race_has_one_winner(context):
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    barrier = Barrier(2)
    def run(action):
        barrier.wait(timeout=5)
        try:
            if action == "checkin":
                repo.check_in(ticket.code)
            else:
                repo.cancel_order(order)
            return "ok"
        except Conflict:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(run, ["checkin", "cancel"])) == ["conflict", "ok"]


def test_organizer_event_cancellation_can_invalidate_checked_in_tickets(context):
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    repo.check_in(ticket.code)
    assert repo.cancel_order(order, force=True)[0].status == "CANCELLED"
    assert repo.cancel_order(order, force=True)[0].status == "CANCELLED"
    with pytest.raises(Conflict):
        repo.check_in(ticket.code)


def test_ticket_access_denies_other_users_and_attendee_checkin(context):
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    app.dependency_overrides[repository] = lambda: repo
    with TestClient(app) as client:
        assert client.post("/check-in", json={"code": ticket.code}).status_code == 403
        app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "attendee")
        assert client.get(f"/tickets/{ticket.ticket_id}").status_code == 403
        assert client.get(f"/tickets/{ticket.ticket_id}/download").status_code == 403
        app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "organizer")
        assert client.post("/check-in", json={"code": ticket.code}).status_code == 403
