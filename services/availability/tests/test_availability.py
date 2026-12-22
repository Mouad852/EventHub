from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
import os
import psycopg
import pytest
from fastapi.testclient import TestClient
from app.adapters.postgres_availability import PostgresAvailability
from app.domain.availability import CapacityUnavailable, Conflict, VerifiedPayment, VerifiedRefund
from app.main import app, get_repository, get_payment_verifier
from app.security import require_internal

DB = os.getenv("AVAILABILITY_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5433/eventhub_availability_test")


@pytest.fixture(autouse=True)
def allow_internal():
    app.dependency_overrides[require_internal] = lambda: None
    yield
    app.dependency_overrides.pop(require_internal, None)

@pytest.fixture
def inventory():
    ticket_type, event_id = uuid4(), uuid4()
    repo = PostgresAvailability(DB)
    with psycopg.connect(DB) as conn:
        conn.execute("INSERT INTO events(event_id,organizer_id,title,venue,city,category,starts_at,status) VALUES (%s,%s,'Test','Room','City','Workshop',clock_timestamp()+interval '1 day','PUBLISHED')", (event_id, uuid4()))
    repo.add_inventory(ticket_type, event_id, 1, 100, "MAD")
    yield repo, ticket_type
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM ticket_holds WHERE ticket_type_id=%s", (ticket_type,))
        conn.execute("DELETE FROM ticket_inventory WHERE ticket_type_id=%s", (ticket_type,))
        conn.execute("DELETE FROM events WHERE event_id=%s", (event_id,))

def test_concurrent_requests_cannot_oversell(inventory):
    repo, ticket_type = inventory
    barrier = Barrier(2)
    def reserve(_):
        barrier.wait(timeout=5)
        try:
            repo.create_hold(uuid4(), ticket_type, 1)
            return "held"
        except CapacityUnavailable:
            return "unavailable"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(reserve, range(2))) == ["held", "unavailable"]


def test_concurrent_retries_for_same_order_return_one_hold(inventory):
    repo, ticket_type = inventory
    order_id = uuid4()
    barrier = Barrier(2)
    def reserve(_):
        barrier.wait(timeout=5)
        return repo.create_hold(order_id, ticket_type, 1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(reserve, range(2))
    assert first.hold_id == second.hold_id
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT count(*) FROM ticket_holds WHERE order_id=%s", (order_id,)).fetchone()[0] == 1
    with pytest.raises(Conflict, match="different hold"):
        repo.create_hold(order_id, ticket_type, 2)

def test_payment_hold_is_protected_and_retry_safe(inventory):
    repo, ticket_type = inventory
    order_id = uuid4()
    hold = repo.create_hold(order_id, ticket_type, 1)
    assert repo.create_hold(order_id, ticket_type, 1).hold_id == hold.hold_id
    assert repo.begin_payment(hold.hold_id).status == "PAYMENT_IN_PROGRESS"
    assert repo.begin_payment(hold.hold_id).status == "PAYMENT_IN_PROGRESS"
    with psycopg.connect(DB) as conn:
        conn.execute("UPDATE ticket_holds SET expires_at=clock_timestamp() - interval '1 minute' WHERE hold_id=%s", (hold.hold_id,))
    with pytest.raises(CapacityUnavailable):
        repo.create_hold(uuid4(), ticket_type, 1)

def test_expired_hold_cannot_start_payment_and_capacity_reused(inventory):
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    with psycopg.connect(DB) as conn:
        conn.execute("UPDATE ticket_holds SET expires_at=clock_timestamp() - interval '1 minute' WHERE hold_id=%s", (hold.hold_id,))
    with pytest.raises(Conflict):
        repo.begin_payment(hold.hold_id)
    assert repo.create_hold(uuid4(), ticket_type, 1).status == "ACTIVE"

def test_http_validation_and_hold(inventory):
    repo, ticket_type = inventory
    app.dependency_overrides[get_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            body = {"order_id": str(uuid4()), "ticket_type_id": str(ticket_type), "quantity": 1}
            assert client.post("/holds", json={**body, "quantity": 0}).status_code == 422
            result = client.post("/holds", json=body)
            assert result.status_code == 201
            assert client.post(f"/holds/{result.json()['hold_id']}/begin-payment").json()["status"] == "PAYMENT_IN_PROGRESS"
    finally:
        app.dependency_overrides.pop(get_repository, None)


def test_payment_cannot_start_if_hold_expires_while_waiting_for_lock(inventory):
    from threading import Event
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    started = Event()

    def start_payment():
        started.set()
        try:
            repo.begin_payment(hold.hold_id)
            return "started"
        except Conflict:
            return "expired"

    with psycopg.connect(DB) as conn:
        conn.execute("SELECT ticket_type_id FROM ticket_inventory WHERE ticket_type_id=%s FOR UPDATE", (ticket_type,))
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(start_payment)
            assert started.wait(timeout=5)
            conn.execute("UPDATE ticket_holds SET expires_at=clock_timestamp() - interval '1 second' WHERE hold_id=%s", (hold.hold_id,))
            conn.commit()
            assert future.result(timeout=30) == "expired"


def test_release_is_idempotent_and_returns_capacity(inventory):
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    assert repo.release_hold(hold.hold_id).status == "RELEASED"
    assert repo.release_hold(hold.hold_id).status == "RELEASED"
    assert repo.create_hold(uuid4(), ticket_type, 1).status == "ACTIVE"
    with pytest.raises(Conflict):
        repo.begin_payment(hold.hold_id)


def test_commit_is_idempotent_and_keeps_capacity(inventory):
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    with pytest.raises(Conflict):
        repo.commit_hold(hold.hold_id, VerifiedPayment(uuid4(), hold.order_id, 100, "MAD", "SUCCEEDED"))
    repo.begin_payment(hold.hold_id)
    with pytest.raises(Conflict):
        repo.release_hold(hold.hold_id)
    payment = VerifiedPayment(uuid4(), hold.order_id, 100, "MAD", "SUCCEEDED")
    assert repo.commit_hold(hold.hold_id, payment).status == "SOLD"
    assert repo.commit_hold(hold.hold_id, payment).status == "SOLD"
    with pytest.raises(Conflict):
        repo.commit_hold(hold.hold_id, VerifiedPayment(uuid4(), hold.order_id, 100, "MAD", "SUCCEEDED"))
    with pytest.raises(Conflict):
        repo.release_hold(hold.hold_id)
    with pytest.raises(CapacityUnavailable):
        repo.create_hold(uuid4(), ticket_type, 1)


def test_begin_payment_and_release_race_only_one_wins(inventory):
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    barrier = Barrier(2)
    def transition(operation):
        barrier.wait(timeout=5)
        try:
            return operation(hold.hold_id).status
        except Conflict:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(transition, [repo.begin_payment, repo.release_hold]))
    assert "conflict" in results
    assert set(results) in ({"PAYMENT_IN_PROGRESS", "conflict"}, {"RELEASED", "conflict"})


def test_hold_transition_http_responses(inventory):
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    app.dependency_overrides[get_repository] = lambda: repo
    class Verifier:
        def get(self, charge_id):
            return VerifiedPayment(charge_id, hold.order_id, 100, "MAD", "SUCCEEDED")
    app.dependency_overrides[get_payment_verifier] = lambda: Verifier()
    try:
        with TestClient(app) as client:
            body = {"charge_id": str(uuid4())}
            assert client.post(f"/holds/{uuid4()}/commit", json=body).status_code == 404
            assert client.post(f"/holds/{hold.hold_id}/commit", json=body).status_code == 409
            assert client.post(f"/holds/{hold.hold_id}/release").json()["status"] == "RELEASED"
            assert client.post(f"/holds/{hold.hold_id}/release").status_code == 200
    finally:
        app.dependency_overrides.pop(get_repository, None)
        app.dependency_overrides.pop(get_payment_verifier, None)


def test_rejects_unverified_or_mismatched_payment(inventory):
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    repo.begin_payment(hold.hold_id)
    for payment in [
        VerifiedPayment(uuid4(), hold.order_id, 100, "MAD", "DECLINED"),
        VerifiedPayment(uuid4(), hold.order_id, 100, "MAD", "REFUNDED"),
        VerifiedPayment(uuid4(), uuid4(), 100, "MAD", "SUCCEEDED"),
        VerifiedPayment(uuid4(), hold.order_id, 99, "MAD", "SUCCEEDED"),
        VerifiedPayment(uuid4(), hold.order_id, 100, "USD", "SUCCEEDED"),
    ]:
        with pytest.raises(Conflict):
            repo.commit_hold(hold.hold_id, payment)
    assert repo.begin_payment(hold.hold_id).status == "PAYMENT_IN_PROGRESS"


def test_provider_unavailable_does_not_commit(inventory):
    from app.adapters.payment_verifier import PaymentVerificationUnavailable
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    repo.begin_payment(hold.hold_id)
    class UnavailableVerifier:
        def get(self, charge_id):
            raise PaymentVerificationUnavailable("provider unavailable")
    app.dependency_overrides[get_repository] = lambda: repo
    app.dependency_overrides[get_payment_verifier] = lambda: UnavailableVerifier()
    try:
        with TestClient(app) as client:
            result = client.post(f"/holds/{hold.hold_id}/commit", json={"charge_id": str(uuid4())})
            assert result.status_code == 503
        assert repo.begin_payment(hold.hold_id).status == "PAYMENT_IN_PROGRESS"
    finally:
        app.dependency_overrides.clear()


def test_declined_matching_charge_releases_protected_hold(inventory):
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    repo.begin_payment(hold.hold_id)
    with pytest.raises(Conflict):
        repo.release_declined(hold.hold_id, VerifiedPayment(uuid4(), hold.order_id, 100, "MAD", "SUCCEEDED"))
    with pytest.raises(Conflict):
        repo.release_declined(hold.hold_id, VerifiedPayment(uuid4(), uuid4(), 100, "MAD", "DECLINED"))
    declined = VerifiedPayment(uuid4(), hold.order_id, 100, "MAD", "DECLINED")
    assert repo.release_declined(hold.hold_id, declined).status == "RELEASED"
    assert repo.release_declined(hold.hold_id, declined).status == "RELEASED"
    assert repo.create_hold(uuid4(), ticket_type, 1).status == "ACTIVE"


def test_cannot_reserve_ticket_type_for_other_event(inventory):
    repo, ticket_type = inventory
    with pytest.raises(Conflict):
        repo.create_hold(uuid4(), ticket_type, 1, uuid4())


def test_release_sold_capacity_only_after_matching_refund(inventory):
    from app.domain.availability import VerifiedRefund
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    repo.begin_payment(hold.hold_id)
    payment = VerifiedPayment(uuid4(), hold.order_id, 100, "MAD", "SUCCEEDED")
    repo.commit_hold(hold.hold_id, payment)
    with pytest.raises(Conflict):
        repo.release_refunded(hold.hold_id, VerifiedRefund(uuid4(), uuid4(), "SUCCEEDED"))
    with pytest.raises(Conflict):
        repo.release_refunded(hold.hold_id, VerifiedRefund(uuid4(), payment.charge_id, "PENDING"))
    refund = VerifiedRefund(uuid4(), payment.charge_id, "SUCCEEDED")
    assert repo.release_refunded(hold.hold_id, refund).status == "RELEASED"
    assert repo.release_refunded(hold.hold_id, refund).status == "RELEASED"
    assert repo.create_hold(uuid4(), ticket_type, 1).status == "ACTIVE"


def test_fenced_payment_in_progress_can_only_release_after_matching_refund(inventory):
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    repo.begin_payment(hold.hold_id)
    payment = VerifiedPayment(uuid4(), hold.order_id, 100, "MAD", "SUCCEEDED")
    with pytest.raises(Conflict):
        repo.prepare_compensation(hold.hold_id, VerifiedPayment(payment.charge_id, uuid4(), 100, "MAD", "SUCCEEDED"))
    with pytest.raises(Conflict):
        repo.prepare_compensation(hold.hold_id, VerifiedPayment(payment.charge_id, hold.order_id, 99, "MAD", "SUCCEEDED"))
    with pytest.raises(Conflict):
        repo.prepare_compensation(hold.hold_id, VerifiedPayment(payment.charge_id, hold.order_id, 100, "MAD", "DECLINED"))
    assert repo.prepare_compensation(hold.hold_id, payment).payment_charge_id == payment.charge_id
    assert repo.prepare_compensation(hold.hold_id, payment).status == "PAYMENT_IN_PROGRESS"
    with pytest.raises(Conflict, match="fenced"):
        repo.commit_hold(hold.hold_id, payment)
    with pytest.raises(Conflict):
        repo.release_declined(hold.hold_id, VerifiedPayment(uuid4(), hold.order_id, 100, "MAD", "DECLINED"))
    with pytest.raises(Conflict):
        repo.release_refunded(hold.hold_id, VerifiedRefund(uuid4(), uuid4(), "SUCCEEDED"))
    with pytest.raises(Conflict):
        repo.release_refunded(hold.hold_id, VerifiedRefund(uuid4(), payment.charge_id, "PENDING"))
    refund = VerifiedRefund(uuid4(), payment.charge_id, "SUCCEEDED")
    assert repo.release_refunded(hold.hold_id, refund).status == "RELEASED"
    assert repo.release_refunded(hold.hold_id, refund).status == "RELEASED"
    assert repo.create_hold(uuid4(), ticket_type, 1).status == "ACTIVE"


def test_compensation_fence_races_commit_without_losing_refunded_capacity(inventory):
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    repo.begin_payment(hold.hold_id)
    payment = VerifiedPayment(uuid4(), hold.order_id, 100, "MAD", "SUCCEEDED")
    barrier = Barrier(2)
    def commit():
        barrier.wait(timeout=5)
        try:
            return repo.commit_hold(hold.hold_id, payment).status
        except Conflict:
            return "fenced"
    def prepare():
        barrier.wait(timeout=5)
        return repo.prepare_compensation(hold.hold_id, payment).status
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(commit), pool.submit(prepare)
        assert a.result() in {"SOLD", "fenced"}
        assert b.result() in {"SOLD", "PAYMENT_IN_PROGRESS"}
    with pytest.raises(Conflict):
        repo.commit_hold(hold.hold_id, payment)
    assert repo.release_refunded(hold.hold_id, VerifiedRefund(uuid4(), payment.charge_id, "SUCCEEDED")).status == "RELEASED"


def test_unfenced_in_progress_hold_cannot_be_released_by_refund(inventory):
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    repo.begin_payment(hold.hold_id)
    with pytest.raises(Conflict):
        repo.release_refunded(hold.hold_id, VerifiedRefund(uuid4(), uuid4(), "SUCCEEDED"))
    assert repo.get_hold(hold.hold_id).status == "PAYMENT_IN_PROGRESS"


def test_prepare_compensation_api_requires_matching_provider_charge(inventory):
    from app.adapters.payment_verifier import PaymentVerificationUnavailable
    repo, ticket_type = inventory
    hold = repo.create_hold(uuid4(), ticket_type, 1)
    repo.begin_payment(hold.hold_id)
    charge_id = uuid4()
    class Verifier:
        def get(self, charge):
            return VerifiedPayment(charge, uuid4(), 100, "MAD", "SUCCEEDED")
    app.dependency_overrides[get_repository] = lambda: repo
    app.dependency_overrides[get_payment_verifier] = lambda: Verifier()
    try:
        with TestClient(app) as client:
            assert client.post(f"/holds/{hold.hold_id}/prepare-compensation", json={"charge_id":str(charge_id)}).status_code == 409
            def unavailable(_):
                raise PaymentVerificationUnavailable("unavailable")
            app.dependency_overrides[get_payment_verifier] = lambda: type("Unavailable", (), {"get":staticmethod(unavailable)})()
            assert client.post(f"/holds/{hold.hold_id}/prepare-compensation", json={"charge_id":str(charge_id)}).status_code == 503
        with psycopg.connect(DB) as conn:
            assert conn.execute("SELECT compensation_pending,payment_charge_id FROM ticket_holds WHERE hold_id=%s", (hold.hold_id,)).fetchone() == (False, None)
    finally:
        app.dependency_overrides.pop(get_repository, None)
        app.dependency_overrides.pop(get_payment_verifier, None)


def test_compensation_cannot_reuse_another_holds_charge(inventory):
    repo, ticket_type = inventory
    with psycopg.connect(DB) as conn:
        conn.execute("UPDATE ticket_inventory SET capacity=2 WHERE ticket_type_id=%s", (ticket_type,))
    first = repo.create_hold(uuid4(), ticket_type, 1)
    second = repo.create_hold(uuid4(), ticket_type, 1)
    repo.begin_payment(first.hold_id); repo.begin_payment(second.hold_id)
    charge = uuid4()
    repo.prepare_compensation(first.hold_id, VerifiedPayment(charge, first.order_id, 100, "MAD", "SUCCEEDED"))
    with pytest.raises(Conflict, match="already used"):
        repo.prepare_compensation(second.hold_id, VerifiedPayment(charge, second.order_id, 100, "MAD", "SUCCEEDED"))
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT compensation_pending,payment_charge_id FROM ticket_holds WHERE hold_id=%s", (second.hold_id,)).fetchone() == (False, None)
