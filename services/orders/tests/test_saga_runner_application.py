from contextlib import contextmanager
from uuid import uuid4

import pytest

from app.application.booking import RemoteError
from app.application.saga_runner import PersistenceFailure, SagaRunner
from app.domain.order import Order


class Session:
    def __init__(self):
        self.order_id = uuid4()
        self.saga = {"order_id": self.order_id, "stage": "HOLD", "context": {}, "attempts": 0, "traceparent": None}
        self.events = [Order.create(order_id=self.order_id, attendee_id=uuid4(), event_id=uuid4(), ticket_type_id=uuid4(), quantity=1)]
        self.retries, self.transitions = [], []

    def claim(self): return self.saga
    def load_events(self, order_id): return self.events
    def retry(self, saga, reason): self.retries.append(reason)
    def transition(self, *args): self.transitions.append(args)


class Store:
    def __init__(self, session): self.session = session
    @contextmanager
    def transaction(self): yield self.session


class Tracing:
    @contextmanager
    def stage(self, stage, traceparent): yield "captured-trace"


def test_successful_stage_writes_transition_using_ports():
    session = Session()
    class Services:
        def hold(self, order):
            return {"status": "ACTIVE", "hold_id": "h", "unit_price_minor": 500, "currency": "MAD"}
    assert SagaRunner(Store(session), Services(), Tracing()).run_once() is True
    args = session.transitions[0]
    assert args[2:] == (2, "BEGIN", "HoldAcquired", {"hold_id": "h", "unit_price_minor": 500, "currency": "MAD"}, "captured-trace")
    assert not session.retries


def test_uncertain_remote_failure_records_retry_without_transition():
    session = Session()
    class Services:
        def hold(self, order): raise RemoteError("availability", None)
    assert SagaRunner(Store(session), Services(), Tracing()).run_once() is True
    assert len(session.retries) == 1 and session.transitions == []


def test_storage_failure_propagates_for_transaction_rollback():
    session = Session()
    def fail(order_id): raise PersistenceFailure("database unavailable")
    session.load_events = fail
    with pytest.raises(PersistenceFailure):
        SagaRunner(Store(session), object(), Tracing()).run_once()
    assert session.retries == [] and session.transitions == []
