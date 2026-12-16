import os
from uuid import uuid4
import psycopg
import pytest
from app.adapters.postgres_orders import PostgresOrderRepository
from app.booking_worker import BookingWorker, RemoteError
from app.domain.order import OrderStatus

DB = os.getenv("ORDERS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5432/eventhub_orders_test")


@pytest.fixture
def order_context():
    repo, attendee = PostgresOrderRepository(DB), uuid4()
    order, _ = repo.create_once(attendee, uuid4(), uuid4(), 2, str(uuid4()))
    yield repo, order
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM booking_sagas WHERE order_id=%s", (order.order_id,))
        conn.execute("DELETE FROM order_events WHERE order_id=%s", (order.order_id,))
        conn.execute("DELETE FROM order_requests WHERE order_id=%s", (order.order_id,))


class Services:
    def __init__(self, outcome="SUCCEEDED", timeout_once=False):
        self.outcome, self.timeout_once = outcome, timeout_once
        self.hold_id, self.charge_id = str(uuid4()), str(uuid4())
        self.release_count, self.issue_count = 0, 0

    def hold(self, order):
        return {"hold_id": self.hold_id, "status": "ACTIVE", "unit_price_minor": 100, "currency": "MAD"}

    def begin_payment(self, hold_id):
        return {"status": "PAYMENT_IN_PROGRESS"}

    def charge(self, order, context):
        if self.timeout_once:
            self.timeout_once = False
            raise RemoteError("payment", None)
        return {"charge_id": self.charge_id, "order_id": str(order.order_id), "amount_minor": 200, "currency": "MAD", "status": self.outcome}

    def commit(self, context):
        return {"status": "SOLD"}

    def release_declined(self, context):
        self.release_count += 1
        return {"status": "RELEASED"}

    def issue(self, context):
        self.issue_count += 1
        return [{"ticket_id": str(uuid4()), "order_id": self.order_id} for _ in range(2)]

    def cancel_tickets(self, order, context):
        return [{"ticket_id": str(uuid4()), "order_id": str(order.order_id), "status": "CANCELLED"} for _ in range(order.quantity)]

    def refund(self, order, context):
        return {"refund_id": str(uuid4()), "charge_id": context["charge_id"], "status": "SUCCEEDED"}

    def release_refunded(self, context):
        self.release_count += 1
        return {"status": "RELEASED"}


def test_saga_confirms_only_after_issued_tickets(order_context):
    repo, order = order_context
    services = Services()
    services.order_id = str(order.order_id)
    worker = BookingWorker(DB, services)
    for _ in range(5):
        assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.PENDING
    assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CONFIRMED
    assert services.issue_count == 1
    assert not worker.run_once()


def test_decline_releases_hold_and_cancels(order_context):
    repo, order = order_context
    services = Services("DECLINED")
    worker = BookingWorker(DB, services)
    for _ in range(4):
        assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CANCELLED
    assert services.release_count == 1
    assert services.issue_count == 0


def test_timeout_persists_retry_without_cancelling(order_context):
    repo, order = order_context
    services = Services(timeout_once=True)
    services.order_id = str(order.order_id)
    worker = BookingWorker(DB, services)
    for _ in range(3):
        assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.PENDING
    with psycopg.connect(DB) as conn:
        stage, attempts = conn.execute("SELECT stage, attempts FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone()
        assert (stage, attempts) == ("CHARGE", 1)
        conn.execute("UPDATE booking_sagas SET next_attempt_at=clock_timestamp() WHERE order_id=%s", (order.order_id,))
    # A new worker instance resumes from persisted state after the failure.
    resumed = BookingWorker(DB, services)
    for _ in range(4):
        assert resumed.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CONFIRMED


def test_confirmed_order_cancels_only_after_refund_and_release(order_context):
    repo, order = order_context
    services = Services()
    services.order_id = str(order.order_id)
    worker = BookingWorker(DB, services)
    for _ in range(6):
        assert worker.run_once()
    assert repo.request_cancellation(order.order_id).status == OrderStatus.CANCELLING
    assert repo.request_cancellation(order.order_id).status == OrderStatus.CANCELLING
    for _ in range(2):
        assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CANCELLING
    assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CANCELLED
    assert services.release_count == 1


def test_used_ticket_rejects_cancellation_without_refund(order_context):
    repo, order = order_context
    services = Services()
    services.order_id = str(order.order_id)
    worker = BookingWorker(DB, services)
    for _ in range(6):
        assert worker.run_once()
    repo.request_cancellation(order.order_id)
    def reject(*_):
        raise RemoteError("tickets", 409)
    services.cancel_tickets = reject
    assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CONFIRMED
    assert services.release_count == 0


def test_refund_timeout_keeps_order_cancelling_and_retries(order_context):
    repo, order = order_context
    services = Services()
    services.order_id = str(order.order_id)
    worker = BookingWorker(DB, services)
    for _ in range(6):
        assert worker.run_once()
    repo.request_cancellation(order.order_id)
    assert worker.run_once()  # tickets invalidated
    real_refund = services.refund
    def timeout(*_):
        raise RemoteError("payment", None)
    services.refund = timeout
    assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CANCELLING
    assert services.release_count == 0
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT stage FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone()[0] == "REFUND"
        conn.execute("UPDATE booking_sagas SET next_attempt_at=clock_timestamp() WHERE order_id=%s", (order.order_id,))
    services.refund = real_refund
    assert worker.run_once()
    assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CANCELLED


def test_organizer_cancellation_while_booking_finishes_refunds_order(order_context):
    repo, order = order_context
    services = Services()
    services.order_id = str(order.order_id)
    worker = BookingWorker(DB, services)
    for _ in range(3):
        assert worker.run_once()
    # The event is cancelled while payment processing is underway.
    assert repo.request_event_cancellation(order.event_id, order.order_id).status == OrderStatus.PENDING
    for _ in range(7):
        assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CANCELLED
    assert services.release_count == 1


def test_organizer_cancellation_cannot_target_another_event(order_context):
    from app.application.orders import InvalidOrderTransition
    repo, order = order_context
    with pytest.raises(InvalidOrderTransition):
        repo.request_event_cancellation(uuid4(), order.order_id)
