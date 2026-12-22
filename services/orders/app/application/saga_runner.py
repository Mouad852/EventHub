"""Run one durable saga transition through storage and tracing ports."""
from contextlib import AbstractContextManager
import logging
from typing import Protocol

from app.application.booking import BookingServices, RemoteError, advance
from app.domain.order import Order, OrderEvent
from app.domain.saga_failure import classify_failure


LOG = logging.getLogger("booking-worker")


class PersistenceFailure(Exception):
    """Storage failed; the surrounding transaction must roll back."""


class SagaSession(Protocol):
    def claim(self) -> dict | None: ...
    def load_events(self, order_id) -> list[OrderEvent]: ...
    def retry(self, saga: dict, reason: str) -> None: ...
    def transition(self, saga: dict, context: dict, sequence: int, stage: str,
                   event_name: str | None, event_data: dict | None, traceparent: str | None) -> None: ...


class SagaStore(Protocol):
    def transaction(self) -> AbstractContextManager[SagaSession]: ...


class StageTracing(Protocol):
    def stage(self, stage: str, traceparent: str | None) -> AbstractContextManager[str | None]: ...


class SagaRunner:
    def __init__(self, store: SagaStore, services: BookingServices, tracing: StageTracing):
        self.store, self.services, self.tracing = store, services, tracing

    def run_once(self) -> bool:
        with self.store.transaction() as session:
            saga = session.claim()
            if not saga:
                return False
            stage_parent = None
            try:
                events = session.load_events(saga["order_id"])
                order = Order.replay(events)
                context = dict(saga["context"])
                with self.tracing.stage(saga["stage"], saga["traceparent"]) as stage_parent:
                    stage, event_name, event_data = advance(self.services, saga["stage"], order, context)
            except RemoteError as exc:
                decision = classify_failure(saga["stage"], exc.service, exc.status, bool(context.get("organizer_cancel")))
                if decision is None:
                    session.retry(saga, str(exc))
                    LOG.warning("Booking step will retry: stage=%s reason=%s", saga["stage"], exc)
                    return True
                if decision.compensation_reason:
                    context["compensation_reason"] = decision.compensation_reason
                stage, event_name, event_data = decision.stage, decision.event, {"reason": decision.reason}
            except PersistenceFailure:
                raise
            except Exception:
                LOG.exception("Unexpected saga error; recording a retry")
                session.retry(saga, "Unexpected worker error; inspect service logs")
                return True
            session.transition(saga, context, len(events) + 1, stage, event_name, event_data, stage_parent)
            return True
