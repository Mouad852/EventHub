import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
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

    def prepare_compensation(self, context):
        return {"hold_id":context["hold_id"], "order_id":self.order_id, "payment_charge_id":context["charge_id"], "status":"PAYMENT_IN_PROGRESS"}

    def release_declined(self, context):
        self.release_count += 1
        return {"status": "RELEASED"}

    def issue(self, context):
        self.issue_count += 1
        return [{"ticket_id": str(uuid4()), "order_id": self.order_id, "hold_id":context["hold_id"], "status":"ISSUED"} for _ in range(2)]

    def cancel_tickets(self, order, context):
        return [{"ticket_id": str(uuid4()), "order_id": str(order.order_id), "status": "CANCELLED"} for _ in range(order.quantity)]

    def block_issuance(self, order, context):
        return {"status":"BLOCKED", "tickets":[]}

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


def test_two_workers_do_not_claim_the_same_saga_step(order_context):
    repo, order = order_context
    entered, release = Event(), Event()

    class BlockingServices(Services):
        def __init__(self):
            super().__init__()
            self.hold_calls = 0

        def hold(self, order):
            self.hold_calls += 1
            entered.set()
            assert release.wait(10), "First worker did not receive a release signal"
            return super().hold(order)

    services = BlockingServices()
    first, second = BookingWorker(DB, services), BookingWorker(DB, services)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(first.run_once)
        try:
            assert entered.wait(10), "First worker did not claim the saga"
            assert second.run_once() is False
            assert services.hold_calls == 1
        finally:
            release.set()
        assert future.result(timeout=10) is True

    with psycopg.connect(DB) as conn:
        stage = conn.execute("SELECT stage FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone()[0]
        events = conn.execute("SELECT event_type FROM order_events WHERE order_id=%s ORDER BY sequence_number", (order.order_id,)).fetchall()
    assert stage == "BEGIN"
    assert [row[0] for row in events] == ["OrderCreated", "HoldAcquired"]
    assert repo.get(order.order_id).status == OrderStatus.PENDING


def test_failed_transition_rolls_back_event_and_saga_update(order_context, monkeypatch):
    from app.adapters.postgres_saga import PostgresSagaSession
    from app.application.saga_runner import PersistenceFailure

    repo, order = order_context
    original = PostgresSagaSession.transition

    def fail_after_writes(session, *args):
        original(session, *args)
        raise PersistenceFailure("synthetic storage failure")

    monkeypatch.setattr(PostgresSagaSession, "transition", fail_after_writes)
    with pytest.raises(PersistenceFailure):
        BookingWorker(DB, Services()).run_once()
    with psycopg.connect(DB) as conn:
        stage = conn.execute("SELECT stage FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone()[0]
        events = conn.execute("SELECT event_type FROM order_events WHERE order_id=%s ORDER BY sequence_number", (order.order_id,)).fetchall()
    assert stage == "HOLD"
    assert [row[0] for row in events] == ["OrderCreated"]
    assert repo.get(order.order_id).status == OrderStatus.PENDING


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


def test_permanent_ticket_failure_blocks_refunds_then_releases(order_context):
    repo, order = order_context
    services = Services()
    def permanent(_):
        raise RemoteError("tickets", 409)
    services.issue = permanent
    worker = BookingWorker(DB, services)
    for _ in range(5):
        assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CANCELLING
    assert services.release_count == 0
    assert worker.run_once()  # fence issuance
    assert services.release_count == 0
    assert worker.run_once()  # refund
    assert services.release_count == 0
    assert worker.run_once()  # release confirmed-refund hold
    assert repo.get(order.order_id).status == OrderStatus.CANCELLED
    assert services.release_count == 1
    with psycopg.connect(DB) as conn:
        reason = conn.execute("SELECT payload->>'reason' FROM order_events WHERE order_id=%s AND event_type='OrderCancelled'", (order.order_id,)).fetchone()[0]
    assert reason == "ticket_issuance_failed"


def test_compensation_waits_for_ticket_fence_and_uncertain_refund(order_context):
    repo, order = order_context
    services = Services()
    def permanent(_): raise RemoteError("tickets", 409)
    services.issue = permanent
    worker = BookingWorker(DB, services)
    for _ in range(5): worker.run_once()
    def unavailable(*_): raise RemoteError("tickets", None)
    services.block_issuance = unavailable
    worker.run_once()
    assert services.release_count == 0
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT stage FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone()[0] == "COMPENSATE_TICKETS"
        conn.execute("UPDATE booking_sagas SET next_attempt_at=clock_timestamp() WHERE order_id=%s", (order.order_id,))
    services.block_issuance = lambda *_: {"status":"BLOCKED", "tickets":[]}
    worker.run_once()
    real_refund = services.refund
    def timeout(*_): raise RemoteError("payment", None)
    services.refund = timeout
    worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CANCELLING
    assert services.release_count == 0
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT stage FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone()[0] == "REFUND"
        conn.execute("UPDATE booking_sagas SET next_attempt_at=clock_timestamp() WHERE order_id=%s", (order.order_id,))
    services.refund = real_refund
    resumed = BookingWorker(DB, services)
    resumed.run_once(); resumed.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CANCELLED


def test_transient_ticket_failure_retries_instead_of_refunding(order_context):
    repo, order = order_context
    services = Services()
    def unavailable(_): raise RemoteError("tickets", 503)
    services.issue = unavailable
    worker = BookingWorker(DB, services)
    for _ in range(5): worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.PENDING
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT stage,attempts FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone() == ("ISSUE",1)
    assert services.release_count == 0


def test_compensation_does_not_refund_if_ticket_fence_needs_review(order_context):
    repo, order = order_context
    services = Services()
    def conflict(*_): raise RemoteError("tickets", 409)
    services.issue = conflict
    services.block_issuance = conflict
    worker = BookingWorker(DB, services)
    for _ in range(6): worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CANCELLING
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT stage,attempts FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone() == ("COMPENSATE_TICKETS",1)
        assert not conn.execute("SELECT 1 FROM order_events WHERE order_id=%s AND event_type='RefundSucceeded'", (order.order_id,)).fetchone()
    assert services.release_count == 0


@pytest.mark.parametrize("problem", ["cancelled", "duplicate"])
def test_cancelled_or_duplicate_tickets_never_confirm_order(order_context, problem):
    repo, order = order_context
    services = Services()
    def invalid(context):
        item = {"ticket_id":str(uuid4()), "order_id":str(order.order_id), "hold_id":context["hold_id"], "status":"CANCELLED" if problem == "cancelled" else "ISSUED"}
        other = {**item, "ticket_id":str(uuid4())} if problem == "cancelled" else item.copy()
        return [item, other]
    services.issue = invalid
    worker = BookingWorker(DB, services)
    for _ in range(5): worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.PENDING
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT stage,attempts FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone() == ("ISSUE",1)


def test_commit_conflict_verifies_and_fences_before_refund(order_context):
    repo, order = order_context
    services = Services()
    services.order_id = str(order.order_id)
    def conflict(_): raise RemoteError("availability", 409)
    services.commit = conflict
    worker = BookingWorker(DB, services)
    for _ in range(4): assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CANCELLING
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT stage FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone()[0] == "COMPENSATE_PREPARE"
    assert worker.run_once()  # validate payment and fence allocation
    assert worker.run_once()  # block ticket issuance
    assert worker.run_once()  # refund
    assert services.release_count == 0
    assert worker.run_once()  # verified release
    assert repo.get(order.order_id).status == OrderStatus.CANCELLED
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT payload->>'reason' FROM order_events WHERE order_id=%s AND event_type='OrderCancelled'", (order.order_id,)).fetchone()[0] == "allocation_commit_failed"


def test_commit_timeout_is_retried_without_compensation(order_context):
    repo, order = order_context
    services = Services()
    def timeout(_): raise RemoteError("availability", None)
    services.commit = timeout
    worker = BookingWorker(DB, services)
    for _ in range(4): assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.PENDING
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT stage,attempts FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone() == ("COMMIT",1)
    assert services.release_count == 0


def test_commit_conflict_with_failed_verification_never_refunds(order_context):
    repo, order = order_context
    services = Services()
    def conflict(_): raise RemoteError("availability", 409)
    services.commit = conflict
    services.prepare_compensation = conflict
    worker = BookingWorker(DB, services)
    for _ in range(5): assert worker.run_once()
    assert repo.get(order.order_id).status == OrderStatus.CANCELLING
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT stage,attempts FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone() == ("COMPENSATE_PREPARE",1)
        assert not conn.execute("SELECT 1 FROM order_events WHERE order_id=%s AND event_type='RefundSucceeded'", (order.order_id,)).fetchone()
    assert services.release_count == 0


def test_unexpected_worker_failure_is_recorded_without_exception_data(order_context):
    repo, order = order_context
    services = Services()
    def invalid(_): raise ValueError("sensitive provider content")
    services.hold = invalid
    assert BookingWorker(DB, services).run_once()
    assert repo.get(order.order_id).status == OrderStatus.PENDING
    with psycopg.connect(DB) as conn:
        stage, attempts, error = conn.execute("SELECT stage,attempts,last_error FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone()
    assert (stage,attempts,error) == ("HOLD",1,"Unexpected worker error; inspect service logs")


def test_invalid_event_stream_is_recorded_for_operator_review(order_context):
    from psycopg.types.json import Jsonb
    repo, order = order_context
    with psycopg.connect(DB) as conn:
        conn.execute("INSERT INTO order_events(event_id,order_id,sequence_number,event_type,schema_version,payload) VALUES (%s,%s,2,'UnknownEvent',1,%s)", (uuid4(),order.order_id,Jsonb({})))
    assert BookingWorker(DB, Services()).run_once()
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT stage,attempts,last_error FROM booking_sagas WHERE order_id=%s", (order.order_id,)).fetchone() == ("HOLD",1,"Unexpected worker error; inspect service logs")
