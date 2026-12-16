from typing import Protocol
from uuid import UUID

from app.domain.order import OrderEvent


class ConcurrencyError(Exception):
    """The order stream changed since the caller last read it."""


class OrderEventStore(Protocol):
    def load(self, order_id: UUID) -> list[OrderEvent]:
        """Return the events for an order in sequence order."""

    def append(
        self,
        order_id: UUID,
        expected_version: int,
        events: list[OrderEvent],
    ) -> None:
        """Append events if the stream is still at the expected version."""
