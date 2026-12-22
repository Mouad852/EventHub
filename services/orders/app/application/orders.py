from typing import Protocol
from uuid import UUID

from app.domain.order import Order


class IdempotencyConflict(Exception):
    """The same idempotency key was used for a different request."""


class OrderNotFound(Exception):
    pass


class InvalidOrderTransition(Exception):
    pass


class OrderRepository(Protocol):
    def create_once(
        self, attendee_id: UUID, event_id: UUID, ticket_type_id: UUID,
        quantity: int, idempotency_key: str,
    ) -> tuple[Order, bool]: ...

    def get(self, order_id: UUID) -> Order | None: ...
    def list_for_attendee(self, attendee_id: UUID, limit: int, offset: int) -> list[Order]: ...
    def request_cancellation(self, order_id: UUID) -> Order: ...
    def request_event_cancellation(self, event_id: UUID, order_id: UUID) -> Order: ...
